"""AuditLogService——对只追加审计轨迹的工作区级读取。

服务职责（M1d-27——docs/API.md §146-158）：

* 把公开的 ``action`` glob（``integration.*``、``case.deleted``、
  ``*``）翻译成 SQL ``LIKE`` 模式（先转义用户输入中的
  ``%`` / ``_`` 字面量；``*`` → ``%``，``?`` → ``_``）。
* 把 ``user_id`` 字符串强制转换为 ``uuid.UUID``（转换失败返回
  ``None``，由调用方决定是 400 还是静默空集）。
* 把组装好的条件交给 :class:`AuditLogRepo` 做 keyset 查询。
* 把连接后的 ``(AuditLog, user_email)`` 行映射为 :class:`AuditLogRead`。

角色 + 租户门禁在路由中完成（``require_role({ADMIN, OWNER})`` +
``require_workspace_membership``）。服务信任 ``ctx.workspace_id``，
并且只发出限定在它上面的查询。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from divine_db.repositories.audit_logs import AuditLogRepo

from divine_api.schemas.audit_log import AuditLogRead

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from divine_api.deps.scope import TenantContext


# 必须在 glob 翻译之前转义的 SQL ``LIKE`` 元字符，避免
# 调用方通过公开的 ``action`` 筛选注入非预期的通配符。
# 先转义 ``\``，使后续的 ``%`` / ``_`` 转义不会自我
# 重复转义。
_LIKE_ESCAPE_CHARS: tuple[str, ...] = ("\\", "%", "_")


def glob_to_like(pattern: str) -> str:
    r"""把公开 glob（``integration.*``、``case_?``）翻译成 SQL LIKE。

        顺序很重要：用户输入中的字面 SQL ``%`` / ``_``
        先被转义（使 ``50%_off`` 匹配字面子串），之后
        才把 ``*`` / ``?`` 映射为 ``%`` / ``_``。Postgres 默认的 LIKE
        转义字符（``\``）与我们的相同，因此仓储层的谓词是
        ``column LIKE :pattern ESCAPE '\'``。
    """
    escaped = pattern
    for ch in _LIKE_ESCAPE_CHARS:
        escaped = escaped.replace(ch, "\\" + ch)
    # 随后翻译 glob 通配符。``*`` -> ``%``，``?`` -> ``_``。
    return escaped.replace("*", "%").replace("?", "_")


@dataclass(frozen=True)
class AuditLogPage:
    """返回给路由的服务形状分页（已完成 DTO 映射）。"""

    items: list[AuditLogRead]
    next_cursor: tuple[datetime, str] | None


class AuditLogService:
    """以游标分页 + glob 筛选读取工作区审计轨迹。"""

    def __init__(self, session: AsyncSession, ctx: TenantContext) -> None:
        self._session = session
        self._ctx = ctx

    async def list_page(
        self,
        *,
        cursor: tuple[datetime, str] | None,
        action: str | None,
        resource_type: str | None,
        user_id: uuid.UUID | None,
        from_ts: datetime | None,
        to_ts: datetime | None,
        limit: int,
    ) -> AuditLogPage:
        """取一页按 keyset 分页、限定到该工作区的审计行。"""
        action_pattern = glob_to_like(action) if action is not None else None
        repo = AuditLogRepo(self._session)
        rows, next_cursor = await repo.list_paginated_filtered(
            workspace_id=self._ctx.workspace_id,
            cursor=cursor,
            action_pattern=action_pattern,
            resource_type=resource_type,
            user_id=user_id,
            from_ts=from_ts,
            to_ts=to_ts,
            limit=limit,
        )
        items = [
            AuditLogRead(
                id=row[0].id,
                workspace_id=row[0].workspace_id,
                user_id=str(row[0].user_id) if row[0].user_id is not None else None,
                user_email=row[1],
                action=row[0].action,
                resource_type=row[0].resource_type,
                resource_id=row[0].resource_id,
                details=row[0].metadata_json,
                created_at=row[0].created_at,
            )
            for row in rows
        ]
        return AuditLogPage(items=items, next_cursor=next_cursor)
