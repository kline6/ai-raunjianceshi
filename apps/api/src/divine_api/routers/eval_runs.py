"""评测框架端点（M4-8）——``POST /eval/runs`` + ``GET /eval/runs/:id``。

对内置金标准夹具（``eval/fixtures``，M4-8a）运行确定性的无 LLM 评测，
并持久化一条 :class:`EvalRun` 记录。需 ADMIN+。
夹具目录由 ``DIVINE_EVAL_FIXTURES_DIR`` 解析（默认相对于进程 cwd 的
``eval/fixtures``）。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException, status
from divine_db.models.eval_run import EvalRun
from divine_db.repositories.eval_runs import EvalRunRepo
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.schemas.eval import (
    EvalFixtureResult,
    EvalFixturesEnvelope,
    EvalRunListEnvelope,
    EvalRunListItem,
    EvalRunPublic,
    EvalRunRequest,
    EvalSuiteInfo,
)
from divine_api.services.eval_service import list_suites, run_eval

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/v1", tags=["eval"])

_EVAL_ROLES: set[Role] = {Role.ADMIN, Role.OWNER}
_ZERO_MODEL_ID = "deterministic-zero"


def _fixtures_dir() -> Path:
    """解析金标准评测夹具目录，且不依赖进程 cwd。

    打包部署以任意 cwd 运行 uvicorn，因此过去相对于 cwd 的
    ``eval/fixtures`` 默认值会报 400（"fixtures dir not found"）。
    按以下顺序解析：显式的环境变量覆盖 → 相对 cwd → 随包分发的数据
    → 仓库检出目录（从本文件向上查找）。最后回落到相对于 cwd 的默认值，
    使那条 400 消息仍具可操作性。
    """
    env = os.environ.get("DIVINE_EVAL_FIXTURES_DIR")
    if env:
        return Path(env)

    candidates = [Path("eval/fixtures").resolve()]
    # 作为包数据分发——真实部署会把夹具打进 wheel。
    try:
        from importlib.resources import files

        candidates.append(Path(str(files("divine_api"))) / "eval_fixtures")
    except (ModuleNotFoundError, TypeError, OSError):
        pass
    # 开发检出：从本模块向上找到含 eval/fixtures 的仓库根目录。
    candidates.extend(parent / "eval" / "fixtures" for parent in Path(__file__).resolve().parents)

    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return Path("eval/fixtures")


def _to_public(row: EvalRun) -> EvalRunPublic:
    raw = row.results_json.get("results", []) if isinstance(row.results_json, dict) else []
    results = [EvalFixtureResult.model_validate(r) for r in raw if isinstance(r, dict)]
    return EvalRunPublic(
        id=row.id,
        suite_name=row.eval_suite_name,
        fixtures_count=row.fixtures_count,
        passed=row.passed,
        failed=row.failed,
        model_id=row.model_id,
        run_at=row.run_at,
        results=results,
    )


@router.post(
    "/eval/runs",
    response_model=EvalRunPublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(_EVAL_ROLES))],
)
async def create_eval_run(
    body: EvalRunRequest,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> EvalRunPublic:
    """对内置夹具运行确定性评测集合并持久化结果。"""
    fixtures_dir = _fixtures_dir()
    if not fixtures_dir.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"eval fixtures dir not found: {fixtures_dir}",
        )
    result = run_eval(fixtures_dir, suite_name=body.suite_name)
    row = EvalRun(
        workspace_id=ctx.workspace_id,
        eval_suite_name=result.suite_name,
        fixtures_count=result.fixtures_count,
        passed=result.passed,
        failed=result.failed,
        model_id=_ZERO_MODEL_ID,
        results_json={
            "results": [
                {"suite": r.suite, "fixture": r.fixture, "passed": r.passed, "detail": r.detail}
                for r in result.results
            ]
        },
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _to_public(row)


def _score_pct(passed: int, total: int) -> float:
    return round(100.0 * passed / total, 1) if total else 0.0


@router.get(
    "/eval/runs",
    response_model=EvalRunListEnvelope,
    dependencies=[Depends(require_role(_EVAL_ROLES))],
)
async def list_eval_runs(
    suite: str | None = None,
    limit: int = 50,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> EvalRunListEnvelope:
    """按从新到旧返回评测执行历史，供评分回归看板使用（M5-2）。"""
    rows = await EvalRunRepo(session).list_by_workspace(
        ctx.workspace_id, suite_name=suite, limit=min(max(limit, 1), 100)
    )
    return EvalRunListEnvelope(
        items=[
            EvalRunListItem(
                id=r.id,
                suite_name=r.eval_suite_name,
                fixtures_count=r.fixtures_count,
                passed=r.passed,
                failed=r.failed,
                score_pct=_score_pct(r.passed, r.fixtures_count),
                model_id=r.model_id,
                run_at=r.run_at,
            )
            for r in rows
        ]
    )


@router.get(
    "/eval/fixtures",
    response_model=EvalFixturesEnvelope,
    dependencies=[Depends(require_role(_EVAL_ROLES))],
)
async def list_eval_fixtures(
    _ctx: TenantContext = Depends(require_workspace_membership),
) -> EvalFixturesEnvelope:
    """列出内置金标准数据集及每周 CI 评分所用的夹具数量（M5-2）。"""
    fixtures_dir = _fixtures_dir()
    if not fixtures_dir.is_dir():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"eval fixtures dir not found: {fixtures_dir}",
        )
    return EvalFixturesEnvelope(
        items=[EvalSuiteInfo(suite=s.suite, fixtures=s.fixtures) for s in list_suites(fixtures_dir)]
    )


@router.get(
    "/eval/runs/{eval_run_id}",
    response_model=EvalRunPublic,
    dependencies=[Depends(require_role(_EVAL_ROLES))],
)
async def get_eval_run(
    eval_run_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> EvalRunPublic:
    """获取单次评测执行；不存在或属于其他工作区时 404。"""
    row = await session.get(EvalRun, eval_run_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="eval run not found")
    return _to_public(row)
