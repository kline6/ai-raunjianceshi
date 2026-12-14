"""项目读取 + 写入端点（docs/API.md §3.2）。

读取路径：工作区作用域、分页、默认过滤 ``deleted_at IS NULL``。

写入接口面（M1d-5）覆盖 ``POST /projects``、``PATCH /projects/:id``、
``DELETE /projects/:id?confirmCascade=...`` 与 ``POST /projects/:id/restore``。
所有写入端点按 ``docs/API.md
§3.2`` 由 ``Role.ADMIN / OWNER`` 门禁——QA 与 VIEWER 可读但不能变更项目。
级联软删除会在单个事务里给子测试集 + 用例打墓碑；恢复只翻转
项目的墓碑。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.repositories.projects import ProjectRepo
from divine_shared.domain.enums import Role
from divine_shared.schemas.pagination import Page, PageMeta

from divine_api.auth.db import get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.routers._pagination import decode_cursor_or_400, encode_next
from divine_api.schemas.project import (
    ProjectCreate,
    ProjectPublic,
    ProjectUpdate,
)
from divine_api.services.project_service import (
    ConfirmCascadeRequiredError,
    ImmutableSlugError,
    InvalidGatingSuiteError,
    ProjectService,
    SlugConflictError,
)
from divine_api.ws.publisher import publish_event

router = APIRouter(prefix="/api/v1", tags=["projects"])

# 按 docs/API.md §3.2，每个变更端点共用的角色门禁——项目
# CRUD 仅限 ADMIN/OWNER（QA 可以编写用例，但不拥有项目）。
_WRITER_ROLES: set[Role] = {Role.ADMIN, Role.OWNER}
_writer_dep = require_role(_WRITER_ROLES)


def _build_service(session: AsyncSession, ctx: TenantContext) -> ProjectService:
    return ProjectService(ctx, ProjectRepo(session))


def _error_envelope(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    """按 docs/API.md §3 规定的规范 ``{"error": {...}}`` 载荷。"""
    return {"error": {"code": code, "message": message, "details": details}}


def _raise_slug_conflict(exc: SlugConflictError) -> None:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=_error_envelope(
            "DUPLICATE_PROJECT_SLUG",
            f"Project slug {exc.slug!r} is already in use in this workspace.",
            {"slug": exc.slug},
        ),
    )


def _raise_immutable_slug() -> None:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=_error_envelope(
            "IMMUTABLE_SLUG",
            "Project slug is immutable; create a new project to rename it.",
            {"resourceType": "project"},
        ),
    )


def _raise_invalid_gating_suite(exc: InvalidGatingSuiteError) -> None:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=_error_envelope(
            "INVALID_GATING_SUITE",
            "Gating suite must belong to the same project.",
            {"suiteId": exc.suite_id, "projectId": exc.project_id},
        ),
    )


def _raise_confirm_cascade_required(exc: ConfirmCascadeRequiredError) -> None:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=_error_envelope(
            "CONFIRM_CASCADE_REQUIRED",
            "Project has child suites — re-issue with confirmCascade=true to cascade.",
            {
                "suiteCount": exc.suite_count,
                "caseCount": exc.case_count,
                "resourceType": "project",
            },
        ),
    )


# ---------------------------------------------------------------------------
# 读取端点
# ---------------------------------------------------------------------------


@router.get("/projects", response_model=Page[ProjectPublic])
async def list_projects(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> Page[ProjectPublic]:
    """列出当前工作区的有效项目，键集分页。"""
    decoded = decode_cursor_or_400(cursor)
    rows, next_keyset = await ProjectRepo(session).list_by_workspace_paginated(
        ctx.workspace_id, cursor=decoded, limit=limit
    )
    return Page[ProjectPublic](
        items=[ProjectPublic.model_validate(r) for r in rows],
        meta=PageMeta(next_cursor=encode_next(next_keyset), limit=limit),
    )


@router.get("/projects/{project_id}", response_model=ProjectPublic)
async def get_project(
    project_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> ProjectPublic:
    """返回单个有效项目；跨工作区或已打墓碑时 404。"""
    row = await ProjectRepo(session).get_active_by_id(project_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    return ProjectPublic.model_validate(row)


# ---------------------------------------------------------------------------
# M1d-5 写入端点
# ---------------------------------------------------------------------------


@router.post(
    "/projects",
    response_model=ProjectPublic,
    status_code=status.HTTP_201_CREATED,
)
async def create_project(
    body: ProjectCreate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> ProjectPublic:
    """在当前工作区下创建项目（仅限 ADMIN/OWNER）。"""
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.create(body)
    except SlugConflictError as exc:
        # 服务层已回滚；映射为 409。
        _raise_slug_conflict(exc)
    await session.commit()
    project_row = await ProjectRepo(session).get_active_by_id(outcome.project.id)
    if project_row is None:  # pragma: no cover——flush 后的行必然存在
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)
    public = ProjectPublic.model_validate(project_row)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return public


@router.patch("/projects/{project_id}", response_model=ProjectPublic)
async def update_project(
    project_id: str,
    body: ProjectUpdate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> ProjectPublic:
    """修补元数据（仅限 ADMIN/OWNER）。

    Slug 不可变——带 ``slug`` 字段的 PATCH 返回 400
    ``IMMUTABLE_SLUG``。``gating_suite_id`` 必须属于目标项目，
    否则返回 400 ``INVALID_GATING_SUITE``。
    """
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.update(project_id, body)
    except ImmutableSlugError:
        await session.rollback()
        _raise_immutable_slug()
    except InvalidGatingSuiteError as exc:
        await session.rollback()
        _raise_invalid_gating_suite(exc)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    await session.commit()
    project_row = await ProjectRepo(session).get_active_by_id(outcome.project.id)
    if project_row is None:  # pragma: no cover——flush 后的行必然存在
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)
    public = ProjectPublic.model_validate(project_row)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return public


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: str,
    request: Request,
    confirm_cascade: bool = Query(default=False, alias="confirmCascade"),
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """软删除项目并级联子测试集 + 用例（需带 ``confirmCascade=true``）。

    成功时返回 204。若目标项目至少有一个有效子测试集，而未带
    ``confirmCascade=true``，则返回 409
    ``CONFIRM_CASCADE_REQUIRED``，并附带 ``suiteCount`` / ``caseCount`` /
    ``resourceType``。
    """
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.soft_delete_with_cascade(project_id, confirm_cascade=confirm_cascade)
    except ConfirmCascadeRequiredError as exc:
        await session.rollback()
        _raise_confirm_cascade_required(exc)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
async def restore_project(
    project_id: str,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """复活一个软删除的项目（幂等；子资源保持墓碑状态）。

    成功恢复后再次 POST 返回 204（幂等）。**不会**
    自动恢复子测试集 + 用例——请分别通过
    ``POST /suites/:id/restore`` / ``POST /test-cases/:id/restore`` 恢复。
    """
    svc = _build_service(session, ctx)
    outcome = await svc.restore(project_id)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
