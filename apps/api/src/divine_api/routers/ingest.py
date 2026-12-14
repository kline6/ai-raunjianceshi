"""生命周期上报端点（Phase 2，方案 A）。

``divine test`` 生命周期在执行前发布生成的用例，
并把每个完成的测试追加到同一次执行。传统的单次上报仍
受支持。写入按租户限定作用域并记录审计日志；绝不入队 ARQ。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import write_audit
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.deps.api_key import tenant_via_api_key_or_session
from divine_api.deps.scope import TenantContext
from divine_api.schemas.ingest import (
    BulkImportBody,
    BulkImportResult,
    ResolveProjectBody,
    ResolveProjectResult,
    RunIngestBody,
    RunIngestResult,
)
from divine_api.services.ingest_service import (
    ProjectNotFoundError,
    RunNotFoundError,
    bulk_import_cases,
    ingest_run,
    resolve_project,
)

router = APIRouter(prefix="/api/v1", tags=["ingest"])

_INGEST_WRITER_ROLES: frozenset[Role] = frozenset({Role.QA, Role.ADMIN, Role.OWNER})


def _require_ingest_writer(
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
) -> TenantContext:
    if ctx.role not in _INGEST_WRITER_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission denied: QA role or higher is required to import test cases or ingest runs.",
        )
    return ctx


@router.post(
    "/ingest/resolve-project",
    response_model=ResolveProjectResult,
    status_code=status.HTTP_200_OK,
)
async def resolve_project_binding(
    body: ResolveProjectBody,
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    session: AsyncSession = Depends(get_async_session),
) -> ResolveProjectResult:
    """校验 / 修复发布方的项目绑定（只读，绝不创建）。"""
    return await resolve_project(session, workspace_id=ctx.workspace_id, body=body)


@router.post(
    "/test-cases/bulk-import",
    response_model=BulkImportResult,
    status_code=status.HTTP_200_OK,
)
async def bulk_import(
    body: BulkImportBody,
    ctx: TenantContext = Depends(_require_ingest_writer),
    session: AsyncSession = Depends(get_async_session),
) -> BulkImportResult:
    """从生命周期载荷 upsert 某测试集的用例 + 步骤（按 sourceRef 幂等）。"""
    try:
        result = await bulk_import_cases(session, workspace_id=ctx.workspace_id, body=body)
    except ProjectNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="lifecycle.bulk_import",
        resource_type="suite",
        resource_id=result.suite_id,
        metadata={"imported": len(result.imported)},
    )
    await session.commit()
    return result


@router.post(
    "/runs/ingest",
    response_model=RunIngestResult,
    status_code=status.HTTP_201_CREATED,
)
async def ingest_completed_run(
    body: RunIngestBody,
    ctx: TenantContext = Depends(_require_ingest_writer),
    session: AsyncSession = Depends(get_async_session),
) -> RunIngestResult:
    """开始、追加或结束一次由外部执行的运行。不入队 ARQ。"""
    try:
        result = await ingest_run(session, workspace_id=ctx.workspace_id, body=body)
    except (ProjectNotFoundError, RunNotFoundError) as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="lifecycle.run_ingest",
        resource_type="run",
        resource_id=result.run_id,
        metadata={"status": result.status, "total": result.total},
    )
    await session.commit()
    return result
