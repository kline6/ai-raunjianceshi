"""审计日志读取端点——工作区作用域的审计轨迹（M1d-27）。

按 ``docs/API.md §146-158`` 实现 ``GET /audit-logs``：游标分页
（``(created_at, id)`` 的不透明 base64）、完整过滤集
（``action`` 通配、``resource_type`` 精确、``user_id`` 精确、``from`` / ``to``
含端点的日期时间区间、``limit`` ≤ 200），以及 ADMIN+ 角色门禁。

这个手动读取接口面不需要 LLM。跨工作区隔离由
``require_workspace_membership`` 强制（它只在按 ``X-Workspace-Id`` 完成成员校验后
才解析租户上下文）；仓库查询还会把每一行额外约束到 ``ctx.workspace_id``，
因此用其他工作区的行伪造的游标只会返回空页，而不会
泄漏数据。

控制台的代理活动流（M1d 之前）曾用同一路径加一个小的有界列表；
那个接口面现在由带 ADMIN+ 角色的 ``GET /audit-logs?action=agent.*``
满足。旧的「小列表」返回形状已移除——所有调用方现在
都收到 ``{items, next_cursor}``。
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from arq.connections import ArqRedis
from fastapi import APIRouter, Depends, HTTPException, Query, status
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.deps.arq import get_arq
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.routers._pagination import decode_cursor_or_400, encode_next
from divine_api.schemas.audit_log import AuditLogsResponse
from divine_api.services.audit_log_service import AuditLogService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/v1", tags=["audit"])

# 按 docs/API.md §163——``GET /audit-logs`` 仅限 ADMIN+。
_AUDIT_READ_ROLES: set[Role] = {Role.ADMIN, Role.OWNER}

# docs/API.md §161 规定的硬上限。超范围的 ``limit`` 返回 400 而不是静默钳制，
# 使客户端请求更大页时不会被悄悄截断。
_LIMIT_MIN = 1
_LIMIT_MAX = 200
_LIMIT_DEFAULT = 50


@router.get(
    "/audit-logs",
    response_model=AuditLogsResponse,
    dependencies=[Depends(require_role(_AUDIT_READ_ROLES))],
)
async def list_audit_logs(
    cursor: str | None = Query(default=None, description="上一页返回的不透明游标。"),
    action: str | None = Query(default=None, description="glob 过滤（如 'integration.*'）。"),
    resource_type: str | None = Query(default=None, description="按 resource_type 精确过滤。"),
    user_id: str | None = Query(default=None, description="按 UUID 精确过滤操作者。"),
    from_: datetime | None = Query(
        default=None, alias="from", description="ISO-8601 起始时间（含边界）。"
    ),
    to: datetime | None = Query(default=None, description="ISO-8601 结束时间（含边界）。"),
    limit: int = Query(default=_LIMIT_DEFAULT, description="每页条数；1..200，默认 50。"),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> AuditLogsResponse:
    """按从新到旧列出工作区审计行，支持游标分页 + 过滤。"""
    if limit < _LIMIT_MIN or limit > _LIMIT_MAX:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(f"invalid limit: must be between {_LIMIT_MIN} and {_LIMIT_MAX} (got {limit})"),
        )
    decoded_cursor = decode_cursor_or_400(cursor)
    parsed_user_id = _parse_user_id_or_400(user_id)

    page = await AuditLogService(session, ctx).list_page(
        cursor=decoded_cursor,
        action=action,
        resource_type=resource_type,
        user_id=parsed_user_id,
        from_ts=from_,
        to_ts=to,
        limit=limit,
    )
    return AuditLogsResponse(
        items=page.items,
        next_cursor=encode_next(page.next_cursor),
    )


_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_RESTORE_QUEUE = "divine:runs"


@router.post(
    "/audit/restore",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_role(_AUDIT_READ_ROLES))],
)
async def restore_audit_month(
    from_: str = Query(alias="from", description="要恢复的归档月份，'YYYY-MM'。"),
    ctx: TenantContext = Depends(require_workspace_membership),
    arq: ArqRedis = Depends(get_arq),
) -> dict[str, str]:
    """为工作区重新入队某个已归档审计月份的导入任务（M4-32）。

    该月份存放在 MinIO 冷存储中，形如
    ``s3://<archive>/audit/<workspace>/<YYYY-MM>.jsonl.gz``；``restore_audit_logs``
    执行器任务会把它拉回热表（按行 id 幂等）。ADMIN+。
    """
    if not _MONTH_RE.match(from_):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"invalid 'from': must be 'YYYY-MM' (got {from_!r})",
        )
    job = await arq.enqueue_job(
        "restore_audit_logs",
        ctx.workspace_id,
        from_,
        _queue_name=_RESTORE_QUEUE,
    )
    return {"status": "accepted", "job_id": job.job_id if job is not None else ""}


def _parse_user_id_or_400(raw: str | None) -> uuid.UUID | None:
    """校验 ``?user_id`` 是 UUID，格式错误时返回 400。"""
    if raw is None:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"invalid user_id: must be a UUID (got {raw!r})",
        ) from exc
