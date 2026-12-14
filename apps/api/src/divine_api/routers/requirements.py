"""需求 + 可追溯性读取与写入端点（docs/API.md §3.7）。

读取路径（M1a/M1b）——``GET /requirements``、``GET /requirements/:id``、
``GET /traceability/matrix``——经项目保持工作区作用域。矩阵
由少量批量仓库调用（需求 + 项目用例 + 项目缺陷 + 全部关联）构建，
并在进程内组装——不存在按行的 N+1。

写入路径（M1d-6）——``POST/PATCH/DELETE /requirements``、``POST /requirements/:id/restore``、
``POST/DELETE /requirements/:id/links/...``——按 docs/API.md 角色门禁
要求 ``QA / ADMIN / OWNER``。关联中跨工作区的 ``test_case_id`` 返回 400
``CROSS_WORKSPACE_LINK``（**绝不**返回 404 / 403），使工作区成员身份的
判定口径与 API 其余部分保持一致。幂等的 POST 关联会返回
已存在的关联行。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.repositories.defects import DefectRepo
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.requirements import RequirementRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_shared.domain.enums import Role
from divine_shared.schemas.pagination import Page, PageMeta

from divine_api.auth.db import get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.routers._pagination import decode_cursor_or_400, encode_next
from divine_api.schemas.requirement import (
    MatrixCase,
    MatrixDefect,
    MatrixRequirement,
    RequirementCreate,
    RequirementDetail,
    RequirementLinkCreate,
    RequirementListItem,
    RequirementUpdate,
    TraceabilityMatrix,
)
from divine_api.services.requirement_write_service import (
    CrossWorkspaceLinkError,
    RequirementWriteService,
)
from divine_api.ws.publisher import publish_event

requirements_router = APIRouter(prefix="/api/v1", tags=["requirements"])
traceability_router = APIRouter(prefix="/api/v1", tags=["traceability"])

# 按 docs/API.md §3.7——写入属 QA+（VIEWER 可自由读取但绝不变更）。
_WRITER_ROLES: set[Role] = {Role.QA, Role.ADMIN, Role.OWNER}
_writer_dep = require_role(_WRITER_ROLES)


def _build_write_service(session: AsyncSession, ctx: TenantContext) -> RequirementWriteService:
    """用会话 + 租户上下文组合出 :class:`RequirementWriteService`。"""
    return RequirementWriteService(
        ctx,
        RequirementRepo(session),
        ProjectRepo(session),
        TestCaseRepo(session),
    )


def _error_envelope(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    """按 docs/API.md §3 规定的规范 ``{"error": {...}}`` 载荷。"""
    return {"error": {"code": code, "message": message, "details": details}}


async def _detail_from_id(session: AsyncSession, requirement_id: str) -> RequirementDetail | None:
    """重新加载并把需求渲染为 :class:`RequirementDetail`。"""
    repo = RequirementRepo(session)
    req = await repo.get_by_id(requirement_id)
    if req is None:
        return None
    return RequirementDetail(
        id=req.id,
        project_id=req.project_id,
        public_id=req.public_id,
        title=req.title,
        description=req.description,
        source=req.source,
        external_url=req.external_url,
        case_public_ids=await repo.linked_case_public_ids(req.id),
        defect_public_ids=await repo.linked_defect_public_ids(req.id),
        created_at=req.created_at,
        updated_at=req.updated_at,
    )


async def _project_in_scope(session: AsyncSession, project_id: str, workspace_id: str) -> bool:
    project = await ProjectRepo(session).get_by_id(project_id)
    return project is not None and project.workspace_id == workspace_id


@requirements_router.get("/requirements", response_model=Page[RequirementListItem])
async def list_requirements(
    project_id: str = Query(alias="projectId"),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> Page[RequirementListItem]:
    """列出项目的需求及其关联数量；跨工作区时 404。"""
    if not await _project_in_scope(session, project_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    repo = RequirementRepo(session)
    decoded = decode_cursor_or_400(cursor)
    rows, next_keyset = await repo.list_by_project_paginated(
        project_id, cursor=decoded, limit=limit
    )
    counts = await repo.link_counts([r.id for r in rows])
    return Page[RequirementListItem](
        items=[
            RequirementListItem(
                id=r.id,
                project_id=r.project_id,
                public_id=r.public_id,
                title=r.title,
                description=r.description,
                source=r.source,
                external_url=r.external_url,
                link_count=counts.get(r.id, 0),
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            for r in rows
        ],
        meta=PageMeta(next_cursor=encode_next(next_keyset), limit=limit),
    )


@requirements_router.get("/requirements/{requirement_id}", response_model=RequirementDetail)
async def get_requirement(
    requirement_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> RequirementDetail:
    """返回需求及其关联的用例 + 缺陷公开 id；跨工作区时 404。

    软删除的需求不可见（404），以保持公开 id 命名空间
    与列表端点一致。用 ``POST /restore`` 把它们找回。
    """
    repo = RequirementRepo(session)
    req = await repo.get_by_id(requirement_id)
    if (
        req is None
        or req.deleted_at is not None
        or not await _project_in_scope(session, req.project_id, ctx.workspace_id)
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="requirement not found")
    return RequirementDetail(
        id=req.id,
        project_id=req.project_id,
        public_id=req.public_id,
        title=req.title,
        description=req.description,
        source=req.source,
        external_url=req.external_url,
        case_public_ids=await repo.linked_case_public_ids(req.id),
        defect_public_ids=await repo.linked_defect_public_ids(req.id),
        created_at=req.created_at,
        updated_at=req.updated_at,
    )


# ---------------------------------------------------------------------------
# M1d-6 写入端点
# ---------------------------------------------------------------------------


@requirements_router.post(
    "/requirements",
    response_model=RequirementDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_requirement(
    body: RequirementCreate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> RequirementDetail:
    """在 ``project_id`` 下创建需求；``REQ-N`` 公开 id 由监听器分配。"""
    svc = _build_write_service(session, ctx)
    outcome = await svc.create(body)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    await session.commit()
    detail = await _detail_from_id(session, outcome.requirement.id)
    if detail is None:  # pragma: no cover——与并发删除存在竞态
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="requirement missing"
        )
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@requirements_router.patch(
    "/requirements/{requirement_id}",
    response_model=RequirementDetail,
)
async def update_requirement(
    requirement_id: str,
    body: RequirementUpdate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> RequirementDetail:
    """修补元数据；只应用出现的字段（``exclude_unset=True``）。"""
    svc = _build_write_service(session, ctx)
    outcome = await svc.update(requirement_id, body)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="requirement not found")
    await session.commit()
    detail = await _detail_from_id(session, outcome.requirement.id)
    if detail is None:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="requirement missing"
        )
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@requirements_router.delete(
    "/requirements/{requirement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_requirement(
    requirement_id: str,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """软删除；再次删除返回 404（该行已隐藏）。"""
    svc = _build_write_service(session, ctx)
    outcome = await svc.soft_delete(requirement_id)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="requirement not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )


@requirements_router.post(
    "/requirements/{requirement_id}/restore",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def restore_requirement(
    requirement_id: str,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """清除 ``deleted_at`` 墓碑。对已生效的行幂等。"""
    svc = _build_write_service(session, ctx)
    outcome = await svc.restore(requirement_id)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="requirement not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )


@requirements_router.post(
    "/requirements/{requirement_id}/links",
    status_code=status.HTTP_201_CREATED,
)
async def create_requirement_link(
    requirement_id: str,
    body: RequirementLinkCreate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> dict[str, str]:
    """把需求关联到某测试用例。要求同一工作区。

    跨工作区的 ``test_case_id`` → 400 ``CROSS_WORKSPACE_LINK``（两个工作区 id 都
    放进 ``details``）。幂等：重复 POST 已存在的组合返回 ``201`` 与
    已存在的关联 id（不额外写审计 / WS 行）。
    """
    svc = _build_write_service(session, ctx)
    try:
        outcome = await svc.create_link(requirement_id, body.test_case_id)
    except CrossWorkspaceLinkError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_error_envelope(
                "CROSS_WORKSPACE_LINK",
                "Requirement and case belong to different workspaces.",
                {
                    "requirementId": exc.requirement_id,
                    "caseId": exc.case_id,
                    "requirementWorkspaceId": exc.requirement_workspace_id,
                    "caseWorkspaceId": exc.case_workspace_id,
                },
            ),
        ) from exc
    if outcome is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="requirement or case not found"
        )
    await session.commit()
    # 只有确实插入了行时才发布 WS 事件（跳过幂等路径）。
    if not outcome.ws_payload.get("idempotent"):
        await publish_event(
            request,
            topic=f"workspace:{ctx.workspace_id}",
            event=outcome.ws_event,
            data=outcome.ws_payload,
        )
    return {
        "id": outcome.link.id,
        "requirement_id": outcome.link.requirement_id,
        "case_id": outcome.link.case_id,
    }


@requirements_router.delete(
    "/requirements/{requirement_id}/links/{case_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_requirement_link(
    requirement_id: str,
    case_id: str,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """移除一个关联。需求越界**或**关联已不存在时返回 404。"""
    svc = _build_write_service(session, ctx)
    outcome = await svc.delete_link(requirement_id, case_id)
    if outcome is None or outcome is False:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="link not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event="requirement.link.deleted",
        data={"requirementId": requirement_id, "caseId": case_id},
    )


@traceability_router.get("/traceability/matrix", response_model=TraceabilityMatrix)
async def traceability_matrix(
    project_id: str = Query(alias="projectId"),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> TraceabilityMatrix:
    """项目的完整可追溯性网格（docs/API.md §3.7）；跨工作区时 404。"""
    if not await _project_in_scope(session, project_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")

    req_repo = RequirementRepo(session)
    requirements = await req_repo.list_by_project(project_id)
    cases = await TestCaseRepo(session).list_by_project(project_id)
    defects = await DefectRepo(session).list_by_requirement_project(project_id)
    links = await req_repo.links_by_project(project_id)

    # 用例的 id -> public_id 查找表；需求 -> [用例公开 id]，来源于关联。
    case_public_by_id = {c.id: c.public_id for c in cases}
    tests_by_req: dict[str, list[str]] = {r.id: [] for r in requirements}
    for link in links:
        public = case_public_by_id.get(link.case_id)
        if public is not None:
            tests_by_req.setdefault(link.requirement_id, []).append(public)
    defects_by_req: dict[str, list[str]] = {r.id: [] for r in requirements}
    for d in defects:
        if d.requirement_id is not None:
            defects_by_req.setdefault(d.requirement_id, []).append(d.public_id)

    return TraceabilityMatrix(
        requirements=[
            MatrixRequirement(
                id=r.public_id,
                record_id=r.id,
                title=r.title,
                tests=sorted(tests_by_req.get(r.id, [])),
                defects=sorted(defects_by_req.get(r.id, [])),
            )
            for r in requirements
        ],
        cases=[
            MatrixCase(id=c.public_id, record_id=c.id, name=c.name, source=c.source, status=c.status)
            for c in cases
        ],
        defects=[
            MatrixDefect(id=d.public_id, title=d.title, severity=d.severity, status=d.status)
            for d in defects
        ],
    )
