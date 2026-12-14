"""缺陷读取 + M1d-9 写入端点（docs/API.md §3.6）——直接按工作区作用域。

缺陷自带 ``workspace_id``，因此作用域就是直接的列检查。时间线是
该缺陷合成的 ``created`` 事件，随后是按时间升序的 audit_log 行
（由 ``DefectRepo.timeline`` 构建）。

写入接口面（M1d-9）：``POST /defects``（手动登记，``SUIT-N`` 公开 id）、
``PATCH /defects/:id``（状态流转 + 指派人 + 严重级别），以及
``POST /defects/:id/sync-external``。变更操作按 docs/API.md 角色表由
``Role.QA / ADMIN / OWNER`` 门禁——VIEWER 可读但绝不可变更。矩阵之外的
状态流转以 400
``INVALID_STATUS_TRANSITION`` 报出；在适配器注册表随 M1d-11+ 交付之前，
sync-external 以 501
``ADAPTER_NOT_REGISTERED`` 报出。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.repositories.defects import DefectRepo
from divine_db.repositories.projects import ProjectRepo
from divine_shared.domain.enums import DefectStatus, Role, Severity
from divine_shared.schemas.pagination import Page, PageMeta

from divine_api.auth.db import get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.routers._pagination import decode_cursor_or_400, encode_next
from divine_api.schemas.defect import (
    DefectCreate,
    DefectDetail,
    DefectListItem,
    DefectTimelineEntry,
    DefectUpdate,
    ExternalIssuePublic,
)
from divine_api.services.defect_service import (
    AdapterNotRegisteredError,
    DefectService,
    InvalidStatusTransitionError,
    LinkedResourceMissingError,
)
from divine_api.ws.publisher import publish_event

router = APIRouter(prefix="/api/v1", tags=["defects"])


# 按 docs/API.md 角色表，每个变更端点共用的角色门禁。
_WRITER_ROLES: set[Role] = {Role.QA, Role.ADMIN, Role.OWNER}
_writer_dep = require_role(_WRITER_ROLES)


def _error_envelope(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    """按 docs/API.md §3 规定的规范 ``{"error": {...}}`` 载荷。"""
    return {"error": {"code": code, "message": message, "details": details}}


def _build_detail(
    defect: Any,
    *,
    case_public: str | None,
    run_public: str | None,
    req_public: str | None,
    external: list[ExternalIssuePublic],
) -> DefectDetail:
    """用 ORM 行 + 解析好的链接组装规范的详情载荷。"""
    return DefectDetail(
        id=defect.id,
        public_id=defect.public_id,
        workspace_id=defect.workspace_id,
        title=defect.title,
        description=defect.description,
        severity=defect.severity,
        status=defect.status,
        component=defect.component,
        assignee_id=defect.assignee_id,
        run_id=defect.run_id,
        failure_message=defect.stack_trace,
        diagnosis_summary=defect.agent_diagnosis,
        diagnosis_confidence=defect.agent_confidence,
        agent_diagnosis_kind=defect.agent_diagnosis_kind,
        created_by=defect.created_by,
        created_at=defect.created_at,
        updated_at=defect.updated_at,
        resolved_at=defect.resolved_at,
        test_case_public_id=case_public,
        run_public_id=run_public,
        requirement_public_id=req_public,
        external_issues=external,
    )


async def _build_detail_from_id(
    session: AsyncSession, workspace_id: str, defect_id: str
) -> DefectDetail:
    """提交后重新加载并物化详情 DTO（作为路由响应）。"""
    repo = DefectRepo(session)
    defect = await repo.get_by_id(defect_id)
    if defect is None or defect.workspace_id != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="defect missing"
        )
    case_public, run_public, req_public = await repo.resolve_link_public_ids(defect)
    external = await repo.get_external_issues(defect.id)
    return _build_detail(
        defect,
        case_public=case_public,
        run_public=run_public,
        req_public=req_public,
        external=[ExternalIssuePublic.model_validate(e) for e in external],
    )


@router.get("/defects", response_model=Page[DefectListItem])
async def list_defects(
    status_: DefectStatus | None = Query(default=None, alias="status"),
    severity: Severity | None = Query(default=None),
    assignee_id: uuid.UUID | None = Query(default=None, alias="assigneeId"),
    component: str | None = Query(default=None),
    project_id: str | None = Query(default=None, alias="projectId"),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> Page[DefectListItem]:
    """按条件列出工作区的缺陷，键集分页。"""
    if project_id is not None:
        project = await ProjectRepo(session).get_by_id(project_id)
        if project is None or project.workspace_id != ctx.workspace_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    decoded = decode_cursor_or_400(cursor)
    rows, next_keyset = await DefectRepo(session).list_by_workspace(
        ctx.workspace_id,
        project_id=project_id,
        status=status_,
        severity=severity,
        assignee_id=assignee_id,
        component=component,
        cursor=decoded,
        limit=limit,
    )
    return Page[DefectListItem](
        items=[DefectListItem.model_validate(r) for r in rows],
        meta=PageMeta(next_cursor=encode_next(next_keyset), limit=limit),
    )


@router.get("/defects/{defect_id}", response_model=DefectDetail)
async def get_defect(
    defect_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> DefectDetail:
    """返回缺陷及其关联的公开 id 与外部 issue；跨工作区时 404。"""
    repo = DefectRepo(session)
    defect = await repo.get_in_workspace(ctx.workspace_id, defect_id)
    if defect is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="defect not found")
    case_public, run_public, req_public = await repo.resolve_link_public_ids(defect)
    external = await repo.get_external_issues(defect.id)
    return _build_detail(
        defect,
        case_public=case_public,
        run_public=run_public,
        req_public=req_public,
        external=[ExternalIssuePublic.model_validate(e) for e in external],
    )


@router.get("/defects/{defect_id}/timeline", response_model=list[DefectTimelineEntry])
async def get_defect_timeline(
    defect_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> list[DefectTimelineEntry]:
    """按时间升序返回该缺陷的创建事件 + 审计行；跨工作区时 404。"""
    repo = DefectRepo(session)
    defect = await repo.get_in_workspace(ctx.workspace_id, defect_id)
    if defect is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="defect not found")
    entries = await repo.timeline(defect.id)
    return [DefectTimelineEntry(at=e.at, action=e.action, actor_id=e.actor_id) for e in entries]


# ---------------------------------------------------------------------------
# M1d-9 写入端点
# ---------------------------------------------------------------------------


def _raise_invalid_transition(exc: InvalidStatusTransitionError) -> None:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=_error_envelope(
            "INVALID_STATUS_TRANSITION",
            (
                f"Defect status transition {exc.from_status.value} -> "
                f"{exc.to_status.value} is not allowed. Set 'force': true to override."
            ),
            {
                "from": exc.from_status.value,
                "to": exc.to_status.value,
            },
        ),
    )


def _raise_linked_missing(exc: LinkedResourceMissingError) -> None:
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=_error_envelope(
            "LINKED_RESOURCE_NOT_FOUND",
            f"Linked {exc.field} not found in workspace.",
            {"field": exc.field, "value": exc.value},
        ),
    )


def _raise_adapter_not_registered(exc: AdapterNotRegisteredError) -> None:
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=_error_envelope(
            "ADAPTER_NOT_REGISTERED",
            (
                "No external tracker adapter is registered for this workspace. "
                "Configure a Jira / Linear / GitHub integration first."
            ),
            {"defectId": exc.defect_id},
        ),
    )


@router.post(
    "/defects",
    response_model=DefectDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_defect(
    body: DefectCreate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> DefectDetail:
    """手动登记缺陷（``SUIT-N`` 公开 id，``created_by='user:<id>'``）。"""
    svc = DefectService(ctx, DefectRepo(session))
    try:
        outcome = await svc.create(body)
    except LinkedResourceMissingError as exc:
        await session.rollback()
        _raise_linked_missing(exc)
    await session.commit()
    detail = await _build_detail_from_id(session, ctx.workspace_id, outcome.defect.id)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@router.patch("/defects/{defect_id}", response_model=DefectDetail)
async def update_defect(
    defect_id: str,
    body: DefectUpdate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> DefectDetail:
    """修补状态 / 严重级别 / 指派人 / 描述；遵循流转矩阵。"""
    svc = DefectService(ctx, DefectRepo(session))
    try:
        outcome = await svc.update(defect_id, body)
    except InvalidStatusTransitionError as exc:
        await session.rollback()
        _raise_invalid_transition(exc)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="defect not found")
    await session.commit()
    detail = await _build_detail_from_id(session, ctx.workspace_id, outcome.defect.id)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@router.post("/defects/{defect_id}/sync-external", response_model=DefectDetail)
async def sync_defect_external(
    defect_id: str,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> DefectDetail:
    """强制把该缺陷重新同步到已配置的外部缺陷跟踪系统。

    跨工作区的 id 在抛出 501
    ``ADAPTER_NOT_REGISTERED`` 之前先返回 404——适配器注册表在 M1d-11+ 落地，
    届时会把无条件 501 替换为真正的 Jira / Linear 派发。
    """
    svc = DefectService(ctx, DefectRepo(session))
    try:
        await svc.sync_external(defect_id)
    except AdapterNotRegisteredError as exc:
        _raise_adapter_not_registered(exc)
    # 若执行到这里，说明 ``sync_external`` 返回了 ``None``（跨工作区）——
    # 照搬读取侧的 404 响应外壳，而不是泄漏资源是否存在。
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="defect not found")
