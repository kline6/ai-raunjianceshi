"""测试集读取 + 写入端点（docs/API.md §3.4）——经项目 -> 工作区限定作用域。

测试集没有 ``workspace_id``；作用域通过校验其父项目属于当前工作区
来强制。每个 ``SuitePublic`` 携带计算出的 ``case_count``（未删除用例数），
由一条分组查询批量取得。

写入接口面（M1d-4）覆盖 ``POST /suites``、``PATCH /suites/:id``（含
可选的 ``case_order`` 重排）、``DELETE /suites/:id?confirmCascade=...``
与 ``POST /suites/:id/restore``。所有写入端点按 docs/API.md 角色门禁由
``Role.QA / ADMIN / OWNER`` 门禁——VIEWER 可读但
绝不变更。``case_order`` 校验失败以 400 报出，并在
``details.missing`` / ``details.unknown`` / ``details.duplicate`` 中给出细节；对有子项的
测试集缺少 ``confirmCascade`` 时以 409
``CONFIRM_CASCADE_REQUIRED`` 报出，并附带 ``childCount`` + ``resourceType``。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.suites import SuiteRepo
from divine_shared.domain.enums import Role, TestingApproach

from divine_api.auth.db import get_async_session
from divine_api.deps.api_key import require_api_key_or_role, tenant_via_api_key_or_session
from divine_api.deps.scope import TenantContext
from divine_api.schemas.project import SuitePublic
from divine_api.schemas.suite import SuiteCreate, SuiteUpdate
from divine_api.services.suite_service import (
    CaseOrderMismatchError,
    ConfirmCascadeRequiredError,
    SuiteService,
)
from divine_api.ws.publisher import publish_event

router = APIRouter(prefix="/api/v1", tags=["suites"])

# 按 docs/API.md，每个变更端点共用的角色门禁。
_WRITER_ROLES: set[Role] = {Role.QA, Role.ADMIN, Role.OWNER}
_writer_dep = require_api_key_or_role(_WRITER_ROLES)


async def _project_in_scope(repo: ProjectRepo, project_id: str, workspace_id: str) -> bool:
    project = await repo.get_by_id(project_id)
    return project is not None and project.workspace_id == workspace_id


def _build_service(session: AsyncSession, ctx: TenantContext) -> SuiteService:
    return SuiteService(ctx, SuiteRepo(session), ProjectRepo(session))


def _error_envelope(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    """按 docs/API.md §3 规定的规范 ``{"error": {...}}`` 载荷。"""
    return {"error": {"code": code, "message": message, "details": details}}


async def _suite_public(
    suite_repo: SuiteRepo,
    *,
    suite_id: str,
    project_id: str,
    name: str,
    description: str | None,
    order: int,
    default_testing_approach: TestingApproach | None,
    created_at: datetime,
    updated_at: datetime,
) -> SuitePublic:
    """构建 :class:`SuitePublic` 并带上（刷新后的）``case_count``。"""
    counts = await suite_repo.case_counts([suite_id])
    return SuitePublic(
        id=suite_id,
        project_id=project_id,
        name=name,
        description=description,
        order=order,
        default_testing_approach=default_testing_approach,
        case_count=counts.get(suite_id, 0),
        created_at=created_at,
        updated_at=updated_at,
    )


@router.get("/suites", response_model=list[SuitePublic])
async def list_suites(
    project_id: str = Query(alias="projectId"),
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    session: AsyncSession = Depends(get_async_session),
) -> list[SuitePublic]:
    """列出项目的有效（未删除）测试集；跨工作区时 404。"""
    project_repo = ProjectRepo(session)
    if not await _project_in_scope(project_repo, project_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    suite_repo = SuiteRepo(session)
    rows = await suite_repo.list_by_project(project_id)
    counts = await suite_repo.case_counts([s.id for s in rows])
    return [
        SuitePublic(
            id=s.id,
            project_id=s.project_id,
            name=s.name,
            description=s.description,
            order=s.order,
            default_testing_approach=s.default_testing_approach,
            case_count=counts.get(s.id, 0),
            created_at=s.created_at,
            updated_at=s.updated_at,
        )
        for s in rows
    ]


@router.get("/suites/{suite_id}", response_model=SuitePublic)
async def get_suite(
    suite_id: str,
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    session: AsyncSession = Depends(get_async_session),
) -> SuitePublic:
    """返回有效测试集及其 case_count。已删除或跨工作区时返回 404。"""
    suite_repo = SuiteRepo(session)
    suite = await suite_repo.get_active_by_id(suite_id)
    if suite is None or not await _project_in_scope(
        ProjectRepo(session), suite.project_id, ctx.workspace_id
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")
    counts = await suite_repo.case_counts([suite.id])
    return SuitePublic(
        id=suite.id,
        project_id=suite.project_id,
        name=suite.name,
        description=suite.description,
        order=suite.order,
        default_testing_approach=suite.default_testing_approach,
        case_count=counts.get(suite.id, 0),
        created_at=suite.created_at,
        updated_at=suite.updated_at,
    )


# ---------------------------------------------------------------------------
# M1d-4 写入端点
# ---------------------------------------------------------------------------


def _raise_case_order_mismatch(exc: CaseOrderMismatchError) -> None:
    details = {
        "missing": exc.missing,
        "unknown": exc.unknown,
        "duplicate": exc.duplicates,
    }
    detail = _error_envelope(
        "INVALID_CASE_ORDER",
        "case_order must contain every active case id in the suite exactly once.",
        details,
    )
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _raise_confirm_cascade_required(exc: ConfirmCascadeRequiredError) -> None:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=_error_envelope(
            "CONFIRM_CASCADE_REQUIRED",
            "Suite has child cases — re-issue with confirmCascade=true to soft-delete both.",
            {
                "childCount": exc.child_count,
                "resourceType": "suite",
            },
        ),
    )


@router.post(
    "/suites",
    response_model=SuitePublic,
    status_code=status.HTTP_201_CREATED,
)
async def create_suite(
    body: SuiteCreate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> SuitePublic:
    """在作用域内的项目下创建测试集（仅限 QA+）。"""
    svc = _build_service(session, ctx)
    outcome = await svc.create(body)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    await session.commit()
    suite_repo = SuiteRepo(session)
    public = await _suite_public(
        suite_repo,
        suite_id=outcome.suite.id,
        project_id=outcome.suite.project_id,
        name=outcome.suite.name,
        description=outcome.suite.description,
        order=outcome.suite.order,
        default_testing_approach=outcome.suite.default_testing_approach,
        created_at=outcome.suite.created_at,
        updated_at=outcome.suite.updated_at,
    )
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return public


@router.patch("/suites/{suite_id}", response_model=SuitePublic)
async def update_suite(
    suite_id: str,
    body: SuiteUpdate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> SuitePublic:
    """修补元数据 + 可选地原子重排 ``case_order``（仅限 QA+）。"""
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.update(suite_id, body)
    except CaseOrderMismatchError as exc:
        await session.rollback()
        _raise_case_order_mismatch(exc)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")
    await session.commit()
    suite_repo = SuiteRepo(session)
    public = await _suite_public(
        suite_repo,
        suite_id=outcome.suite.id,
        project_id=outcome.suite.project_id,
        name=outcome.suite.name,
        description=outcome.suite.description,
        order=outcome.suite.order,
        default_testing_approach=outcome.suite.default_testing_approach,
        created_at=outcome.suite.created_at,
        updated_at=outcome.suite.updated_at,
    )
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return public


@router.delete("/suites/{suite_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_suite(
    suite_id: str,
    request: Request,
    confirm_cascade: bool = Query(default=False, alias="confirmCascade"),
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """软删除测试集并级联子用例（需带 ``confirmCascade=true``）。

    成功时返回 204。若测试集至少有一个有效子用例，而未带
    ``confirmCascade=true``，则返回 409
    ``CONFIRM_CASCADE_REQUIRED``，并附带 ``childCount`` + ``resourceType``。
    """
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.soft_delete_with_cascade(suite_id, confirm_cascade=confirm_cascade)
    except ConfirmCascadeRequiredError as exc:
        await session.rollback()
        _raise_confirm_cascade_required(exc)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/suites/{suite_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
async def restore_suite(
    suite_id: str,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """复活一个软删除的测试集（幂等；子资源保持墓碑状态）。

    成功恢复后再次 POST 返回同样的 204（按
    docs/API.md §328）。不会自动恢复子用例——请分别通过
    ``POST /test-cases/:id/restore`` 恢复。
    """
    svc = _build_service(session, ctx)
    outcome = await svc.restore(suite_id)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
