"""执行 / 执行步骤 / 日志 / 产物读取端点（docs/API.md §3.5）。

全部经项目 -> 工作区限定作用域。``GET /runs/:id/logs`` 按 step_order 把每个
RunStep 的 stdout + stderr 拼成一个扁平行流，并用简单的整数行偏移
游标分页（M1a；更细的按块游标随 M3 的实时流一起落地）。产物下载经
aioboto3（对象存储）生成预签名 URL，或对 ``file://`` 产物给出占位。
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import anyio
from arq.connections import ArqRedis
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import write_audit
from divine_db.models.case import TestCase, TestStep
from divine_db.models.run import Artifact, Run, RunStep
from divine_db.models.user import User
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.run_step_logs import RunStepLogRepo
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.runs import RunSummary as DbRunSummary
from divine_db.repositories.suites import SuiteRepo
from divine_shared.domain.enums import Role, RunStatus
from divine_shared.schemas.pagination import Page, PageMeta

from divine_api.auth.db import get_async_session
from divine_api.auth.manager import current_active_user_optional
from divine_api.deps.api_key import tenant_via_api_key_or_session
from divine_api.deps.arq import get_arq
from divine_api.deps.role import require_role
from divine_api.deps.run_dispatch import dispatch_run
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.routers._pagination import decode_cursor_or_400, encode_next
from divine_api.schemas.run import (
    ArtifactPublic,
    ArtifactSignedUrl,
    PlaywrightConfig,
    RunCaseSummary,
    RunDetail,
    RunListItem,
    RunLogItem,
    RunLogPage,
    RunNetworkResponse,
    RunReplayResponse,
    RunReplayStep,
    RunsSummary,
    RunStepPublic,
    RunSummary,
    StateChangePublic,
)
from divine_api.schemas.runs import (
    CreateRunBody,
    CreateSuiteRunBody,
    RerunRunBody,
    RunPublic,
)
from divine_api.services.file_storage import (
    create_media_token,
    get_s3_object_meta,
    is_internal_s3_endpoint,
    presign_s3_get,
    stream_s3_artifact,
    verify_media_token,
)
from divine_api.services.junit_report_service import render_junit
from divine_api.services.replay_service import StateChange, compute_state_delta
from divine_api.services.run_service import RunService
from divine_api.settings import get_settings

_RUN_WRITER_ROLES: frozenset[Role] = frozenset({Role.QA, Role.ADMIN, Role.OWNER})
_require_run_writer = require_role(
    _RUN_WRITER_ROLES,
    message="Permission denied: QA role or higher is required to execute, rerun, or cancel test runs.",
)

# ARQ 队列名与 runner 共用。此处硬编码（而非 import
# ``RunnerSettings``），以免 api 包依赖 runner 包
# ——runner 是独立进程，且其 settings 模块在 import 时就会拉起 redis 客户端。
# 保持与 ``divine_runner.worker.WorkerSettings.queue_name`` 一致。
_RUNS_QUEUE = "divine:runs"
_log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["runs"])


def _public_state_changes(changes: list[StateChange]) -> list[StateChangePublic]:
    return [
        StateChangePublic(path=change.path, op=change.op, before=change.before, after=change.after)
        for change in changes
    ]


async def _project_in_scope(session: AsyncSession, project_id: str, workspace_id: str) -> bool:
    project = await ProjectRepo(session).get_by_id(project_id)
    return project is not None and project.workspace_id == workspace_id


async def _run_in_scope_or_404(session: AsyncSession, run_id: str, workspace_id: str) -> str:
    """把执行引用（内部 id 或形如 ``R-1004`` 的 public_id）解析为
    其内部 id；不存在或跨工作区时 404。

    Web 侧以按工作区的 ``public_id`` 为路由键；步骤/产物查询需要
    内部 id，因此调用方必须使用此处返回的值。
    """
    repo = RunRepo(session)
    resolved = await repo.resolve_id(run_id, workspace_id)
    run = await repo.get_by_id(resolved) if resolved is not None else None
    if run is None or not await _project_in_scope(session, run.project_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    return run.id


async def _reconcile_lazy_interrupted_run(
    session: AsyncSession,
    run: Run,
    steps: list[RunStep] | None = None,
    *,
    commit: bool = True,
) -> bool:
    """若执行处于 RUNNING 且超过 15 分钟无任何活动，则标记为 INTERRUPTED。"""
    if run.status != RunStatus.RUNNING:
        return False
    now = datetime.now(UTC)
    cutoff = timedelta(minutes=15)
    candidates = [run.updated_at, run.started_at, run.created_at]
    if steps:
        candidates.extend([s.completed_at or s.started_at or s.created_at for s in steps])
    elif steps is None:
        latest_step_time = await session.scalar(
            select(
                func.max(
                    func.coalesce(RunStep.completed_at, RunStep.started_at, RunStep.created_at)
                )
            ).where(RunStep.run_id == run.id)
        )
        if isinstance(latest_step_time, datetime):
            candidates.append(latest_step_time)
    valid_candidates = [
        c if c.tzinfo is not None else c.replace(tzinfo=UTC) for c in candidates if c is not None
    ]
    if not valid_candidates:
        return False
    last_activity = max(valid_candidates)
    if now - last_activity > cutoff:
        run.status = RunStatus.INTERRUPTED
        run.completed_at = last_activity
        if run.started_at is not None:
            started = (
                run.started_at
                if run.started_at.tzinfo is not None
                else run.started_at.replace(tzinfo=UTC)
            )
            run.duration_ms = max(0, int((last_activity - started).total_seconds() * 1000))
        meta = dict(run.metadata_json or {})
        reason = "Execution interrupted: run timed out after 15m of inactivity"
        meta["reconciliation"] = reason
        meta["error"] = "Run timed out: no heartbeat or progress update received"
        meta["interrupted"] = True
        run.metadata_json = meta
        await write_audit(
            session,
            workspace_id=run.workspace_id,
            user_id=None,
            action="run.interrupted",
            resource_type="run",
            resource_id=run.id,
            metadata={"reason": reason},
        )
        if commit:
            await session.commit()
        return True
    return False


@router.get("/runs", response_model=Page[RunListItem])
async def list_runs(
    project_id: str = Query(alias="projectId"),
    status_: RunStatus | None = Query(default=None, alias="status"),
    branch: str | None = Query(default=None),
    env: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> Page[RunListItem]:
    """按过滤条件列出项目的执行；项目跨工作区时 404。"""
    if not await _project_in_scope(session, project_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    decoded = decode_cursor_or_400(cursor)
    rows, next_keyset = await RunRepo(session).list_by_project(
        project_id, status=status_, branch=branch, env=env, cursor=decoded, limit=limit
    )
    items: list[RunListItem] = []
    reconciled_any = False
    now = datetime.now(UTC)
    cutoff = timedelta(minutes=15)
    for r in rows:
        if r.status == RunStatus.RUNNING:
            last_activity = r.updated_at or r.started_at or r.created_at
            if last_activity:
                last_act_utc = (
                    last_activity
                    if last_activity.tzinfo is not None
                    else last_activity.replace(tzinfo=UTC)
                )
                if now - last_act_utc > cutoff and await _reconcile_lazy_interrupted_run(
                    session, r, commit=False
                ):
                    reconciled_any = True
        item = RunListItem.model_validate(r)
        item.summary = RunSummary(
            total_steps=r.total_steps,
            passed_steps=r.passed_steps,
            failed_steps=r.failed_steps,
            duration_ms=r.duration_ms,
        )
        items.append(item)
    if reconciled_any:
        await session.commit()
    return Page[RunListItem](
        items=items,
        meta=PageMeta(next_cursor=encode_next(next_keyset), limit=limit),
    )


@router.get("/runs/summary", response_model=RunsSummary)
async def get_runs_summary(
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> RunsSummary:
    """Runs 仪表盘汇总栏的聚合计数（docs/API.md §3.5）。

    计数为工作区作用域（经 ``projects`` join）。``failed`` 把
    ``FAIL`` + ``ERROR`` + ``INTERRUPTED`` 合并，以匹配 Runs UI 的二值结果卡片。
    该静态端点声明在下方动态路由 ``/runs/{run_id}`` 之前，
    以免 FastAPI 的路径匹配器把 ``summary`` 当成 run id。
    """
    cutoff = datetime.now(UTC) - timedelta(minutes=15)
    stale_runs = (
        await session.scalars(
            select(Run).where(
                Run.workspace_id == ctx.workspace_id,
                Run.status == RunStatus.RUNNING,
                func.coalesce(Run.updated_at, Run.started_at, Run.created_at) < cutoff,
            )
        )
    ).all()
    if stale_runs:
        for stale_run in stale_runs:
            await _reconcile_lazy_interrupted_run(session, stale_run, commit=False)
        await session.commit()

    counts = await RunRepo(session).summary_for_workspace(ctx.workspace_id)
    interrupted_count = counts.get(RunStatus.INTERRUPTED.value, 0)
    return RunsSummary(
        active=counts.get(RunStatus.RUNNING.value, 0),
        today=counts.get("today", 0),
        passed=counts.get(RunStatus.PASS.value, 0),
        failed=counts.get(RunStatus.FAIL.value, 0)
        + counts.get(RunStatus.ERROR.value, 0)
        + interrupted_count,
        avg_duration_ms=counts.get("avg_duration_ms", 0),
        queued=counts.get(RunStatus.QUEUED.value, 0),
        interrupted=interrupted_count,
    )


def _extract_run_error_message(
    run: Run,
    summary: DbRunSummary,
    metadata_dict: dict[str, Any],
) -> str | None:
    raw = str(
        metadata_dict.get("error")
        or metadata_dict.get("error_message")
        or metadata_dict.get("interrupted_reason")
        or metadata_dict.get("reconciliation")
        or ""
    ).strip()
    if raw:
        return raw
    if run.status == RunStatus.ERROR and summary.total_steps == 0:
        return "Cannot execute run: selected test cases contain no steps"
    return None


def _extract_snapshot_cases(snapshot_cases: list[Any]) -> list[RunCaseSummary]:
    cases: list[RunCaseSummary] = []
    for item in snapshot_cases:
        if isinstance(item, dict):
            cases.append(
                RunCaseSummary(
                    case_id=str(item.get("case_id", "")),
                    case_public_id=str(item.get("case_public_id", "")),
                    case_title=str(item.get("case_title", "")),
                    total_steps=int(item.get("total_steps") or 0),
                )
            )
    return cases


@router.get("/runs/{run_id}", response_model=RunDetail)
async def get_run(
    run_id: str,
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    session: AsyncSession = Depends(get_async_session),
) -> RunDetail:
    """返回一次执行及其步骤结果汇总；跨工作区时 404。

    接受内部 id **或** Web 侧路由使用的按工作区 ``public_id``（如 ``R-1004``）。
    """
    repo = RunRepo(session)
    resolved = await repo.resolve_id(run_id, ctx.workspace_id)
    pair = await repo.get_with_summary(resolved) if resolved is not None else None
    if pair is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    run, summary = pair
    if not await _project_in_scope(session, run.project_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    steps = list((await session.scalars(select(RunStep).where(RunStep.run_id == run.id))).all())
    if await _reconcile_lazy_interrupted_run(session, run, steps):
        summary.duration_ms = run.duration_ms
    metadata = run.metadata_json or {}
    metadata_dict = metadata if isinstance(metadata, dict) else {}

    coverage = metadata_dict.get("coverageSummary")
    raw_selection = metadata_dict.get("selection")
    planned_cases: list[RunCaseSummary] = []
    snapshot_cases = metadata_dict.get("planned_cases")
    if isinstance(snapshot_cases, list) and snapshot_cases:
        planned_cases = _extract_snapshot_cases(snapshot_cases)
    elif isinstance(raw_selection, list) and raw_selection:
        case_ids = [
            item["case_id"]
            for item in raw_selection
            if isinstance(item, dict) and isinstance(item.get("case_id"), str)
        ]
        if case_ids:
            tc_rows = (
                await session.execute(
                    select(
                        TestCase.id,
                        TestCase.public_id,
                        TestCase.title,
                        func.count(TestStep.id),
                    )
                    .outerjoin(TestStep, TestStep.case_id == TestCase.id)
                    .where(TestCase.id.in_(case_ids))
                    .group_by(TestCase.id, TestCase.public_id, TestCase.title)
                )
            ).all()
            tc_map = {row[0]: (row[1], row[2], int(row[3] or 0)) for row in tc_rows}

            # 对没有快照的历史已完成执行，改为查询已执行的步骤数，
            # 这样当用例后续被编辑时，历史 PASS 执行永远不会报告「未执行的步骤」。
            run_step_counts = (
                await session.execute(
                    select(RunStep.case_id, func.count(RunStep.id))
                    .where(RunStep.run_id == run.id)
                    .group_by(RunStep.case_id)
                )
            ).all()
            executed_map = {row[0]: int(row[1] or 0) for row in run_step_counts}

            for cid in case_ids:
                if cid in tc_map:
                    pid, title, step_count = tc_map[cid]
                    if run.status == RunStatus.PASS and executed_map.get(cid, 0) > 0:
                        step_count = executed_map[cid]
                    planned_cases.append(
                        RunCaseSummary(
                            case_id=cid,
                            case_public_id=pid,
                            case_title=title,
                            total_steps=step_count,
                        )
                    )

    return RunDetail(
        id=run.id,
        public_id=run.public_id,
        project_id=run.project_id,
        name=run.name,
        branch=run.branch,
        commit_sha=run.commit_sha,
        env=run.env,
        trigger=run.trigger,
        status=run.status,
        started_at=run.started_at,
        completed_at=run.completed_at,
        duration_ms=run.duration_ms,
        created_at=run.created_at,
        updated_at=run.updated_at,
        summary=RunSummary(
            total_steps=summary.total_steps,
            passed_steps=summary.passed_steps,
            failed_steps=summary.failed_steps,
            duration_ms=summary.duration_ms,
        ),
        coverage_summary=coverage if isinstance(coverage, dict) else None,
        cases=planned_cases,
        playwright_config=PlaywrightConfig.model_validate(metadata_dict["playwright_config"])
        if "playwright_config" in metadata_dict
        and isinstance(metadata_dict["playwright_config"], dict)
        else None,
        error_message=_extract_run_error_message(run, summary, metadata_dict),
    )


#: 步骤输出随列表响应一并返回，因此有长度上限：一次树形
#: dump 可能达到数兆字节，而完整内容应放在日志流里，
#: 而不是塞进执行步骤表的每一行。
_MAX_STEP_OUTPUT = 8000


def _step_output(stdout: str | None) -> str | None:
    if not stdout:
        return None
    if len(stdout) <= _MAX_STEP_OUTPUT:
        return stdout
    return stdout[:_MAX_STEP_OUTPUT] + "\n… truncated; see the run log for the rest"


@router.get("/runs/{run_id}/steps", response_model=list[RunStepPublic])
async def get_run_steps(
    run_id: str,
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    session: AsyncSession = Depends(get_async_session),
) -> list[RunStepPublic]:
    """返回一次执行的步骤（有序），带结果与用例公开 id；跨工作区时 404。"""
    run_id = await _run_in_scope_or_404(session, run_id, ctx.workspace_id)
    rows = await RunRepo(session).get_steps_with_case_public_id(run_id)

    # 检查是否有步骤的 state_snapshot 缺少动作标题
    missing_action_case_ids: set[str] = set()
    for step, _pub_id, _name, _title in rows:
        snap = step.state_snapshot if isinstance(step.state_snapshot, dict) else {}
        if not (snap.get("action") or snap.get("description") or snap.get("title")):
            missing_action_case_ids.add(step.case_id)

    fallback_actions_by_case: dict[str, list[str]] = {}
    if missing_action_case_ids:
        tc_steps_stmt = (
            select(TestStep.case_id, TestStep.action)
            .where(TestStep.case_id.in_(missing_action_case_ids))
            .order_by(TestStep.case_id, TestStep.order.asc())
        )
        tc_steps_rows = (await session.execute(tc_steps_stmt)).all()
        for cid, action in tc_steps_rows:
            fallback_actions_by_case.setdefault(cid, []).append(action)

    case_step_indices: dict[str, int] = {}
    out: list[RunStepPublic] = []
    for step, public_id, name, case_title in rows:
        snap = step.state_snapshot if isinstance(step.state_snapshot, dict) else {}
        idx_in_case = case_step_indices.get(step.case_id, 0)
        case_step_indices[step.case_id] = idx_in_case + 1

        action_title = str(
            snap.get("action") or snap.get("description") or snap.get("title") or ""
        ).strip()
        if not action_title and step.case_id in fallback_actions_by_case:
            actions_list = fallback_actions_by_case[step.case_id]
            if idx_in_case < len(actions_list):
                action_title = actions_list[idx_in_case]

        out.append(
            RunStepPublic(
                id=step.id,
                run_id=step.run_id,
                case_id=step.case_id,
                case_public_id=public_id,
                case_name=name or "",
                case_title=case_title or "",
                step_order=step.step_order,
                outcome=step.outcome,
                title=action_title,
                type=str(snap.get("type") or "action"),
                started_at=step.started_at,
                completed_at=step.completed_at,
                duration_ms=step.duration_ms,
                error_message=step.error_message,
                stdout=_step_output(step.stdout),
            )
        )
    return out


@router.get("/runs/{run_id}/report.junit", response_class=Response)
async def get_run_junit_report(
    run_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """把一次执行渲染为 JUnit XML 报告供 CI 消费（Jenkins / GHA）。

    确定性且不依赖 LLM：每个测试用例变成一个 ``<testcase>``，由
    其执行步骤汇总而来（优先级 error > failure > skipped > passed）。跨工作区时 404。
    以 ``application/xml`` 返回，CI 任务可直接管道给它的测试报告器。
    """
    repo = RunRepo(session)
    resolved = await repo.resolve_id(run_id, ctx.workspace_id)
    pair = await repo.get_with_summary(resolved) if resolved is not None else None
    if pair is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    run, _ = pair
    if not await _project_in_scope(session, run.project_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    steps = await repo.get_steps_with_case_public_id(run.id)
    xml = render_junit(
        run.name, [(step, public_id) for step, public_id, _name, _title, *_ in steps]
    )
    return Response(content=xml, media_type="application/xml")


@router.get("/runs/{run_id}/replay", response_model=RunReplayResponse)
async def get_run_replay(
    run_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> RunReplayResponse:
    """时间旅行回放：有序步骤 + 每步状态增量（M5-1）。

    确定性且不依赖 LLM——增量是每个步骤捕获的 ``state_snapshot``
    （规范化后的 MCP 输出）与前一步之间的纯 JSON diff。
    第一步的增量为空（无前序状态）。跨工作区时 404。
    """
    run_id = await _run_in_scope_or_404(session, run_id, ctx.workspace_id)
    pairs = await RunRepo(session).get_steps_with_case_public_id(run_id)
    replay_steps: list[RunReplayStep] = []
    prev_snapshot: dict[str, object] | None = None
    for step, public_id, _case_name, _case_title, *_ in pairs:
        snapshot = step.state_snapshot
        delta = compute_state_delta(prev_snapshot, snapshot)
        replay_steps.append(
            RunReplayStep(
                id=step.id,
                step_order=step.step_order,
                case_public_id=public_id,
                outcome=step.outcome,
                duration_ms=step.duration_ms,
                started_at=step.started_at,
                error_message=step.error_message,
                state_snapshot=snapshot,
                delta=_public_state_changes(delta),
            )
        )
        prev_snapshot = snapshot
    return RunReplayResponse(run_id=run_id, steps=replay_steps)


@router.get("/runs/{run_id}/logs", response_model=RunLogPage)
async def get_run_logs(
    run_id: str,
    cursor: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=1000),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> RunLogPage:
    """编排器持久化日志流的游标分页切片（M1c）。

    ``cursor`` 是客户端已见过的最后一个 ``seq``——传 ``0``
    获取流的头部。最多返回 ``limit`` 行，按 ``seq`` 升序，
    并附上用于后续分页的 next ``seq`` 与布尔值
    ``hasMore``，让前端知道何时停止轮询。返回行数少于 ``limit`` 的请求
    就是天然的 EOF 标记。
    """
    run_id = await _run_in_scope_or_404(session, run_id, ctx.workspace_id)
    rows = await RunStepLogRepo(session).list_after(run_id, cursor=cursor, limit=limit)
    items = [
        RunLogItem(seq=r.seq, level=r.level, message=r.message, created_at=r.created_at)
        for r in rows
    ]
    next_cursor = rows[-1].seq if rows else cursor
    return RunLogPage(items=items, next_cursor=next_cursor, has_more=len(rows) == limit)


@router.get("/runs/{run_id}/artifacts", response_model=list[ArtifactPublic])
async def get_run_artifacts(
    run_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> list[ArtifactPublic]:
    """列出一次执行的产物；执行跨工作区时 404。"""
    run_id = await _run_in_scope_or_404(session, run_id, ctx.workspace_id)
    rows = await RunRepo(session).get_artifacts(run_id)
    return [ArtifactPublic.model_validate(r) for r in rows]


_ARTIFACT_SIGNED_URL_TTL_SECONDS = 3600

_SAFE_INLINE_MIME_TYPES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "image/gif",
    "video/webm",
    "video/mp4",
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/ogg",
    "audio/webm",
    "text/plain",
}


def _safe_filename(url_or_name: str) -> str:
    unquoted = unquote(url_or_name)
    base = unquoted.replace("\\", "/").split("/")[-1].split("?")[0]
    cleaned = "".join(c for c in base if c.isascii() and (c.isalnum() or c in "._- "))
    cleaned = cleaned.strip()[:128]
    return cleaned or "artifact"


def _parse_http_range(range_header: str | None, file_size: int) -> tuple[int, int] | None:
    """解析 HTTP Range 头（bytes=start-end）。

    返回闭区间的 (start, end)，未请求有效/受支持的范围时返回 None。
    范围不可满足或为 multipart 时抛 HTTPException(416)。
    """
    if not range_header or file_size <= 0:
        return None
    range_str = range_header.strip()
    if len(range_str) > 512:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Range header too long",
        )
    prefix, sep, val = range_str.partition("=")
    if not sep or prefix.strip().lower() != "bytes":
        return None
    val = val.strip()
    if "," in val:
        # 拒绝 multipart 范围，以防 DoS
        raise HTTPException(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            headers={"Content-Range": f"bytes */{file_size}"},
        )
    parts = val.split("-", 1)
    if len(parts) != 2:
        return None
    start_str, end_str = parts[0].strip(), parts[1].strip()

    if not start_str and not end_str:
        return None

    try:
        if not start_str:
            # 后缀范围：bytes=-200
            suffix = int(end_str)
            if suffix <= 0 or file_size == 0:
                raise HTTPException(
                    status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
                    headers={"Content-Range": f"bytes */{file_size}"},
                )
            start = max(0, file_size - suffix)
            end = file_size - 1
            return start, end
        elif not end_str:
            # 开区间：bytes=500-
            start = int(start_str)
            if start < 0 or start >= file_size:
                raise HTTPException(
                    status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
                    headers={"Content-Range": f"bytes */{file_size}"},
                )
            return start, file_size - 1
        else:
            # 切片：bytes=0-499
            start = int(start_str)
            end = int(end_str)
            if start < 0 or start > end or start >= file_size:
                raise HTTPException(
                    status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
                    headers={"Content-Range": f"bytes */{file_size}"},
                )
            end = min(end, file_size - 1)
            return start, end
    except ValueError:
        # 整数格式错误（如 bytes=foo-bar）：回退为完整内容（200 OK）
        return None


async def _stream_file_range(
    path: Path, start: int, length: int, chunk_size: int = 64 * 1024
) -> AsyncIterator[bytes]:
    file = await anyio.open_file(path, "rb")
    try:
        await file.seek(start)
        remaining = length
        while remaining > 0:
            to_read = min(remaining, chunk_size)
            chunk = await file.read(to_read)
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
    finally:
        await file.aclose()


_ALLOWED_S3_PREFIXES: tuple[str, ...] = ("runs/", "uploads/")


def _bounded_unquote(val: str, max_rounds: int = 5) -> str:
    """反复百分号解码直到稳定或达到 max_rounds，以化解嵌套/双重编码。"""
    curr = val
    for _ in range(max_rounds):
        next_val = unquote(curr)
        if next_val == curr:
            break
        curr = next_val
    return curr


def _validate_s3_location(artifact_url: str) -> tuple[str, str]:
    """校验 S3 产物 URL，限制解码轮数，强制前缀包含与反穿越。

    返回：(bucket, key)
    抛出：HTTPException(400) 或 HTTPException(403)
    """
    settings = get_settings()
    s3_path = artifact_url.removeprefix("s3://")
    if "/" not in s3_path:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid s3 url")
    bucket, raw_key = s3_path.split("/", 1)
    if bucket != settings.s3_bucket:
        _log.warning(
            "artifact.access_rejected: external bucket %s forbidden (expected %s)",
            bucket,
            settings.s3_bucket,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="access to external bucket forbidden",
        )

    unquoted_key = _bounded_unquote(raw_key).replace("\\", "/")
    normalized_key = raw_key.replace("\\", "/")

    if (
        not raw_key
        or not raw_key.strip()
        or ".." in normalized_key
        or ".." in unquoted_key
        or "\x00" in raw_key
        or "\x00" in unquoted_key
        or "%00" in raw_key
        or normalized_key.startswith("/")
        or unquoted_key.startswith("/")
    ):
        _log.warning(
            "artifact.access_rejected: path traversal or invalid key blocked (key=%r)",
            raw_key,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="invalid key path",
        )

    # 前缀包含：key 必须以获准前缀开头（如 runs/、uploads/）
    clean_key = unquoted_key.lstrip("/")
    if not any(clean_key.startswith(prefix) for prefix in _ALLOWED_S3_PREFIXES):
        _log.warning(
            "artifact.access_rejected: key %r does not start with an allowed prefix %r",
            raw_key,
            _ALLOWED_S3_PREFIXES,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="invalid key path",
        )

    return bucket, raw_key


@router.get("/runs/{run_id}/artifacts/{artifact_id}", response_model=ArtifactSignedUrl)
async def get_artifact_signed_url(
    run_id: str,
    artifact_id: str,
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    session: AsyncSession = Depends(get_async_session),
) -> ArtifactSignedUrl:
    """为单个产物返回真实的 S3/MinIO 预签名下载 URL，或流式网关 URL。"""
    run_id = await _run_in_scope_or_404(session, run_id, ctx.workspace_id)
    repo = RunRepo(session)
    artifacts = await repo.get_artifacts(run_id)
    artifact = next((a for a in artifacts if a.id == artifact_id), None)
    if artifact is None or not artifact.url.startswith(("s3://", "local://")):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="artifact not found")

    if artifact.url.startswith("local://"):
        return ArtifactSignedUrl(
            url=f"/api/v1/runs/{run_id}/artifacts/{artifact_id}/raw?workspaceId={ctx.workspace_id}",
            expires_in_seconds=0,
            kind=artifact.kind,
            mime_type=artifact.mime_type,
        )

    settings = get_settings()
    bucket, key = _validate_s3_location(artifact.url)

    use_gateway = settings.s3_force_gateway or (
        not settings.s3_public_endpoint and is_internal_s3_endpoint(settings.s3_endpoint)
    )

    if use_gateway:
        now = int(time.time())
        expires_at = now + _ARTIFACT_SIGNED_URL_TTL_SECONDS
        token = create_media_token(run_id, artifact_id, ctx.workspace_id, expires_at)
        url = (
            f"/api/v1/runs/{run_id}/artifacts/{artifact_id}/raw"
            f"?workspaceId={ctx.workspace_id}&token={token}&expires={expires_at}"
        )
    else:
        url = await presign_s3_get(
            bucket,
            key,
            expires_in=_ARTIFACT_SIGNED_URL_TTL_SECONDS,
        )

    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="artifact.signed_url",
        resource_type="artifact",
        resource_id=artifact.id,
        metadata={"run_id": run_id},
    )
    await session.commit()
    return ArtifactSignedUrl(
        url=url,
        expires_in_seconds=_ARTIFACT_SIGNED_URL_TTL_SECONDS,
        kind=artifact.kind,
        mime_type=artifact.mime_type,
    )


async def _authenticate_raw_request(
    request: Request,
    run_id: str,
    artifact_id: str,
    workspace_id: str | None,
    token: str | None,
    expires: int | None,
    user: User | None,
    session: AsyncSession,
) -> str:
    """通过 HMAC media token 或有效会话/API 密钥认证；返回解析出的 workspace_id。"""
    if token:
        candidate_ws = workspace_id or request.headers.get("X-Workspace-Id")
        if not candidate_ws:
            _log.warning(
                "artifact.access_rejected: workspace not specified for media token (run_id=%s, artifact_id=%s)",
                run_id,
                artifact_id,
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="workspace not specified",
            )
        if not verify_media_token(token, run_id, artifact_id, candidate_ws, expires_at=expires):
            _log.warning(
                "artifact.access_rejected: invalid or expired media token (run_id=%s, artifact_id=%s, ws=%s)",
                run_id,
                artifact_id,
                candidate_ws,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid or expired media token",
            )
        return candidate_ws

    ctx = await tenant_via_api_key_or_session(
        request=request,
        session=session,
        x_workspace_id=request.headers.get("X-Workspace-Id"),
        x_api_key=request.headers.get("X-API-Key"),
        user=user,
    )
    return ctx.workspace_id


async def _resolve_artifact_meta_and_source(
    artifact: Artifact,
) -> tuple[int, str, str | None, Path | None, str, str]:
    """校验产物 scheme，执行反 SSRF/路径穿越检查，并获取元数据。

    返回：(file_size, mime_type, etag, local_path, s3_bucket, s3_key)
    """
    settings = get_settings()
    if artifact.url.startswith("s3://"):
        bucket, key = _validate_s3_location(artifact.url)
        try:
            meta_size, meta_mime, s3_etag = await get_s3_object_meta(bucket, key)
        except HTTPException:
            raise
        except Exception as exc:
            err_code = ""
            if hasattr(exc, "response") and isinstance(exc.response, dict):
                err_code = str(exc.response.get("Error", {}).get("Code", ""))
            if err_code in ("404", "NoSuchKey", "NotFound"):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="artifact not found in storage",
                ) from exc
            _log.error(
                "artifact.storage_error: failed to fetch metadata for %s/%s: %s",
                bucket,
                key,
                exc,
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="storage backend unavailable",
            ) from exc

        file_size = meta_size
        mime_type = artifact.mime_type or meta_mime or "application/octet-stream"
        etag = s3_etag or f"{artifact.id}-{file_size}"
        return file_size, mime_type, etag, None, bucket, key

    if artifact.url.startswith("local://"):
        root = Path(settings.artifacts_dir).resolve()  # noqa: ASYNC240——仅取元数据，本地文件系统
        local_rel = artifact.url.removeprefix("local://")
        unquoted_local = _bounded_unquote(local_rel).replace("\\", "/")
        normalized_local = local_rel.replace("\\", "/")
        if (
            ".." in normalized_local
            or ".." in unquoted_local
            or "\x00" in normalized_local
            or "\x00" in unquoted_local
            or "%00" in normalized_local
        ):
            _log.warning(
                "artifact.access_rejected: local path traversal attempted in %r",
                artifact.url,
            )
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="artifact not found")
        path = (root / unquoted_local).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="artifact not found",
            )
        stat = path.stat()
        mime = artifact.mime_type or "application/octet-stream"
        return stat.st_size, mime, f"{stat.st_mtime_ns}-{stat.st_size}", path, "", ""

    if artifact.url.startswith("file://"):
        root = Path(settings.artifacts_dir).resolve()  # noqa: ASYNC240——仅取元数据，本地文件系统
        raw_path = artifact.url.removeprefix("file://")
        unquoted_raw = _bounded_unquote(raw_path)
        if "\x00" in raw_path or "\x00" in unquoted_raw or "%00" in raw_path:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid file path")
        path = Path(unquoted_raw).resolve()  # noqa: ASYNC240——仅取元数据，本地文件系统
        if not path.is_relative_to(root) or not path.is_file():
            _log.warning(
                "artifact.access_rejected: file path %r outside artifacts_dir %r",
                unquoted_raw,
                str(root),
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="artifact not found",
            )
        stat = path.stat()
        mime = artifact.mime_type or "application/octet-stream"
        return stat.st_size, mime, f"{stat.st_mtime_ns}-{stat.st_size}", path, "", ""

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="unsupported artifact scheme")


def _check_if_none_match(request: Request, etag: str | None) -> Response | None:
    if_none_match = request.headers.get("if-none-match")
    if not (if_none_match and etag):
        return None
    normalized_server = etag.strip().strip('"').removeprefix("W/")
    client_etags = {
        t.strip().strip('"').removeprefix("W/") for t in if_none_match.split(",") if t.strip()
    }
    if "*" in client_etags or normalized_server in client_etags:
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED,
            headers={"ETag": f'"{normalized_server}"'},
        )
    return None


def _build_raw_headers(
    artifact_url: str,
    mime_type: str,
    etag: str | None,
    download: bool,
    is_terminal: bool = False,
) -> dict[str, str]:
    ascii_filename = _safe_filename(artifact_url)
    unquoted = (
        unquote(artifact_url).replace("\\", "/").split("/")[-1].split("?")[0].strip() or "artifact"
    )
    rfc5987_filename = quote(unquoted, safe=".-_")
    mime_lower = mime_type.lower()
    disposition_type = (
        "attachment" if (download or mime_lower not in _SAFE_INLINE_MIME_TYPES) else "inline"
    )
    disposition = (
        f"{disposition_type}; filename=\"{ascii_filename}\"; filename*=UTF-8''{rfc5987_filename}"
    )

    if mime_lower in _SAFE_INLINE_MIME_TYPES and not download:
        if mime_lower.startswith(("video/", "audio/")):
            csp = "default-src 'none'; media-src 'self' blob:; style-src 'unsafe-inline'"
        elif mime_lower.startswith("image/"):
            csp = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"
        else:
            csp = "default-src 'none'; style-src 'unsafe-inline'"
    else:
        csp = "default-src 'none'; sandbox"

    cache_control = "private, max-age=86400, immutable" if is_terminal else "private, max-age=3600"

    headers = {
        "Content-Security-Policy": csp,
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "cross-origin",
        "Access-Control-Expose-Headers": "Content-Range, Accept-Ranges, Content-Length, ETag",
        "Accept-Ranges": "bytes",
        "Content-Disposition": disposition,
        "Cache-Control": cache_control,
    }
    if etag:
        headers["ETag"] = f'"{etag.strip()}"'
    return headers


def _stream_artifact_payload(
    request: Request,
    artifact_url: str,
    mime_type: str,
    headers: dict[str, str],
    file_size: int,
    byte_range: tuple[int, int] | None,
    path: Path | None,
    bucket: str,
    key: str,
) -> Response:
    if byte_range is not None:
        start_byte, end_byte = byte_range
        content_length = end_byte - start_byte + 1
        range_headers = {
            **headers,
            "Content-Range": f"bytes {start_byte}-{end_byte}/{file_size}",
            "Content-Length": str(content_length),
        }
        if request.method == "HEAD":
            return Response(
                status_code=status.HTTP_206_PARTIAL_CONTENT,
                media_type=mime_type,
                headers=range_headers,
            )
        if artifact_url.startswith("s3://"):
            stream = stream_s3_artifact(bucket, key, start_byte=start_byte, end_byte=end_byte)
            return StreamingResponse(
                stream,
                status_code=status.HTTP_206_PARTIAL_CONTENT,
                media_type=mime_type,
                headers=range_headers,
            )
        if path is not None:
            stream = _stream_file_range(path, start=start_byte, length=content_length)
            return StreamingResponse(
                stream,
                status_code=status.HTTP_206_PARTIAL_CONTENT,
                media_type=mime_type,
                headers=range_headers,
            )

    resp_headers = {**headers, "Content-Length": str(file_size)}
    if request.method == "HEAD":
        return Response(status_code=status.HTTP_200_OK, media_type=mime_type, headers=resp_headers)
    if artifact_url.startswith("s3://"):
        stream = stream_s3_artifact(bucket, key)
        return StreamingResponse(
            stream, status_code=status.HTTP_200_OK, media_type=mime_type, headers=resp_headers
        )
    if path is not None:
        return FileResponse(path, media_type=mime_type, headers=headers)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="artifact not found")


@router.get(
    "/runs/{run_id}/artifacts/{artifact_id}/raw",
    operation_id="get_artifact_raw",
)
async def get_artifact_raw(
    request: Request,
    run_id: str,
    artifact_id: str,
    workspaceId: str | None = Query(default=None),
    token: str | None = Query(default=None),
    expires: int | None = Query(default=None),
    download: bool = Query(default=False),
    user: User | None = Depends(current_active_user_optional),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """流式传输单个产物（s3://、local://、file://），支持双重认证、范围请求、ETag 与 MIME 消毒。"""
    return await _handle_artifact_raw(
        request=request,
        run_id=run_id,
        artifact_id=artifact_id,
        workspaceId=workspaceId,
        token=token,
        expires=expires,
        download=download,
        user=user,
        session=session,
    )


@router.head(
    "/runs/{run_id}/artifacts/{artifact_id}/raw",
    operation_id="head_artifact_raw",
)
async def head_artifact_raw(
    request: Request,
    run_id: str,
    artifact_id: str,
    workspaceId: str | None = Query(default=None),
    token: str | None = Query(default=None),
    expires: int | None = Query(default=None),
    download: bool = Query(default=False),
    user: User | None = Depends(current_active_user_optional),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """获取单个产物的元数据响应头，不下载响应体。"""
    return await _handle_artifact_raw(
        request=request,
        run_id=run_id,
        artifact_id=artifact_id,
        workspaceId=workspaceId,
        token=token,
        expires=expires,
        download=download,
        user=user,
        session=session,
    )


async def _handle_artifact_raw(
    request: Request,
    run_id: str,
    artifact_id: str,
    workspaceId: str | None = Query(default=None),
    token: str | None = Query(default=None),
    expires: int | None = Query(default=None),
    download: bool = Query(default=False),
    user: User | None = Depends(current_active_user_optional),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """流式传输单个产物（s3://、local://、file://），支持双重认证、范围请求、ETag 与 MIME 消毒。"""
    resolved_ws_id = await _authenticate_raw_request(
        request, run_id, artifact_id, workspaceId, token, expires, user, session
    )

    run_db_id = await _run_in_scope_or_404(session, run_id, resolved_ws_id)
    repo = RunRepo(session)
    run = await repo.get_by_id(run_db_id)
    is_terminal = bool(
        run is not None
        and run.status
        in {
            RunStatus.PASS,
            RunStatus.FAIL,
            RunStatus.ERROR,
            RunStatus.CANCELLED,
            RunStatus.INTERRUPTED,
        }
    )

    artifacts = await repo.get_artifacts(run_db_id)
    artifact = next((a for a in artifacts if a.id == artifact_id), None)
    if artifact is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="artifact not found",
        )

    file_size, mime_type, etag, path, bucket, key = await _resolve_artifact_meta_and_source(
        artifact
    )

    cached_resp = _check_if_none_match(request, etag)
    if cached_resp is not None:
        return cached_resp

    if token:
        await write_audit(
            session,
            workspace_id=resolved_ws_id,
            user_id=None,
            action="artifact.stream",
            resource_type="artifact",
            resource_id=artifact.id,
            metadata={"run_id": run_id, "token_auth": True, "method": request.method},
        )
        await session.commit()

    base_headers = _build_raw_headers(
        artifact.url, mime_type, etag, download, is_terminal=is_terminal
    )

    range_header = request.headers.get("range")
    byte_range = _parse_http_range(range_header, file_size)

    # RFC 9110 第 13.1.8 节：If-Range 条件求值
    if_range = request.headers.get("if-range")
    if byte_range is not None and if_range and etag:
        norm_if_range = if_range.strip().strip('"').removeprefix("W/")
        norm_etag = etag.strip().strip('"').removeprefix("W/")
        if norm_if_range != norm_etag:
            # 表示已变化：忽略 Range 头，返回完整内容（200 OK）
            byte_range = None

    return _stream_artifact_payload(
        request=request,
        artifact_url=artifact.url,
        mime_type=mime_type,
        headers=base_headers,
        file_size=file_size,
        byte_range=byte_range,
        path=path,
        bucket=bucket,
        key=key,
    )


@router.get("/runs/{run_id}/network", response_model=RunNetworkResponse)
async def get_run_network(
    run_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> RunNetworkResponse:
    """执行期间捕获的网络事件（M1b 桩）。

    校验执行在工作区内（跨工作区 404）并返回空页——
    基于 HAR 的事件提取随 M1c 的 runner 一起落地。前端
    网络标签页今天已能渲染空态，因此现在把这个桩接上
    意味着真实开发中该页面不再 404。
    """
    run_id = await _run_in_scope_or_404(session, run_id, ctx.workspace_id)
    return RunNetworkResponse(items=[])


def _build_run_service(session: AsyncSession, ctx: TenantContext) -> RunService:
    """用会话 + 解析出的租户作用域组合出 :class:`RunService`。

    两个仓库都经服务的 ``_project_in_scope`` 守卫保持工作区感知；
    该辅助函数的存在，是为了让下面的 create / cancel / rerun 处理器保持一行调用，
    也免得后续新增的 M1d 端点再次推导同一套接线。
    """
    return RunService(ctx, RunRepo(session), ProjectRepo(session))


@router.post("/runs", response_model=RunPublic, status_code=status.HTTP_202_ACCEPTED)
async def create_run(
    body: CreateRunBody,
    ctx: TenantContext = Depends(_require_run_writer),
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis | None = Depends(get_arq),
) -> RunPublic:
    """校验选择 + MCP 路由，持久化执行记录，入队 ARQ 任务。

    行写入且任务已入队后即返回 202——runner 会异步把状态
    翻转为 ``RUNNING`` / ``PASS`` / ``FAIL``。元数据 blob 携带原始选择，
    以便重跑（或编排器恢复时）直接复原，无需重新推导测试集顺序。
    """
    svc = _build_run_service(session, ctx)
    playwright_cfg = (
        body.playwright_config.model_dump(by_alias=False)
        if body.playwright_config is not None
        else None
    )
    try:
        run = await svc.create_run(
            project_id=body.project_id,
            name=body.name,
            selection=[item.model_dump(by_alias=False) for item in body.selection],
            branch=body.branch,
            commit_sha=body.commit_sha,
            env=body.env,
            trigger=body.trigger,
            user_id=ctx.user_id,
            mcp_routing_override=body.mcp_routing_override,
            playwright_config=playwright_cfg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    job_id = await dispatch_run(
        mode=get_settings().mode, arq=arq, run_id=run.id, queue_name=_RUNS_QUEUE
    )
    if job_id is not None:
        await svc.attach_arq_job_id(run.id, job_id)
    await session.commit()
    await session.refresh(run)
    return RunPublic.model_validate(run)


@router.post(
    "/suites/{suite_id}/run", response_model=RunPublic, status_code=status.HTTP_202_ACCEPTED
)
async def create_suite_run(
    suite_id: str,
    body: CreateSuiteRunBody,
    ctx: TenantContext = Depends(_require_run_writer),
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis | None = Depends(get_arq),
) -> RunPublic:
    """把测试集中所有有效用例作为**一个**捆绑执行跑起来，然后入队 ARQ 任务。

    QA「跑冒烟/回归测试集」入口：选择由服务端从测试集的
    有效用例推导（按测试集顺序），调用方只需发送执行元数据。
    与 ``POST /runs`` 一样返回 202。测试集跨工作区（"suite not found"）
    或为空（"suite has no active cases"）时返回 400。
    """
    repo = RunRepo(session)
    gate_project_id = await repo.lock_gate_project(ctx.workspace_id, suite_id)
    if body.gating_project_id is not None and body.gating_project_id != gate_project_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "GATE_CHANGED", "message": "Gating suite has changed."},
        )
    if gate_project_id is not None:
        active = await repo.latest_suite_run(gate_project_id, suite_id, active_only=True)
        if active is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "GATE_ALREADY_RUNNING", "message": "Gating suite already active."},
            )
        if 0 in (await SuiteRepo(session).gate_step_counts(suite_id)).values():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "GATE_NO_STEPS", "message": "A gating case has no steps."},
            )
    svc = _build_run_service(session, ctx)
    playwright_cfg = (
        body.playwright_config.model_dump(by_alias=False)
        if body.playwright_config is not None
        else None
    )
    try:
        run = await svc.create_run_for_suite(
            suite_id=suite_id,
            name=body.name,
            branch=body.branch,
            commit_sha=body.commit_sha,
            env=body.env,
            trigger=body.trigger,
            user_id=ctx.user_id,
            mcp_routing_override=body.mcp_routing_override,
            playwright_config=playwright_cfg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    job_id = await dispatch_run(
        mode=get_settings().mode, arq=arq, run_id=run.id, queue_name=_RUNS_QUEUE
    )
    if job_id is not None:
        await svc.attach_arq_job_id(run.id, job_id)
    await session.commit()
    await session.refresh(run)
    return RunPublic.model_validate(run)


# ``POST /runs/:id/cancel`` 会把这些状态转为 CANCELLED。任何
# 其他状态（PASS / FAIL / ERROR / CANCELLED）都是终态并返回 409。
_CANCELLABLE_STATUSES: frozenset[RunStatus] = frozenset({RunStatus.QUEUED, RunStatus.RUNNING})


@router.post("/runs/{run_id}/cancel", response_model=RunPublic)
async def cancel_run(
    run_id: str,
    ctx: TenantContext = Depends(_require_run_writer),
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis | None = Depends(get_arq),
) -> RunPublic:
    """把 QUEUED / RUNNING 的执行转为 CANCELLED，并尽力中止 ARQ 任务。

    数据库状态变更是权威的——即使 ARQ 不可达，执行行
    也会翻转成 CANCELLED，UI 便不再把它显示为进行中。随后我们尝试
    中止在飞的任务（任务已完成/从未启动时为空操作）。执行已处于
    终态时返回 409。
    """
    svc = _build_run_service(session, ctx)
    run = await svc.get(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    if run.status not in _CANCELLABLE_STATUSES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="run not cancellable")
    metadata = run.metadata_json or {}
    job_id_raw = metadata.get("arq_job_id") if isinstance(metadata, dict) else None
    if isinstance(job_id_raw, str) and arq is not None:
        try:
            from arq.jobs import Job as ArqJob

            await ArqJob(job_id_raw, arq, _queue_name=_RUNS_QUEUE).abort()
        except Exception:
            pass
    updated = await svc.update_status(run_id, RunStatus.CANCELLED)
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")
    await session.commit()
    await session.refresh(updated)
    return RunPublic.model_validate(updated)


@router.post("/runs/{run_id}/rerun", response_model=RunPublic, status_code=status.HTTP_202_ACCEPTED)
async def rerun_run(
    run_id: str,
    body: RerunRunBody | None = None,
    failed_only: bool = Query(default=False, alias="failedOnly"),
    ctx: TenantContext = Depends(_require_run_writer),
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis | None = Depends(get_arq),
) -> RunPublic:
    """把源执行的选择克隆成一条新的 QUEUED 行并入队 ARQ 任务。

    支持全量重跑、按 ``case_ids`` 选择性重跑（经 JSON body）、
    或只重跑失败项（经 ``failedOnly=true`` 查询参数或 body）。返回 202。
    """
    svc = _build_run_service(session, ctx)
    src = await svc.get(run_id)
    if src is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="run not found")

    is_failed_only = failed_only or (body.failed_only if body else False)
    target_case_ids = body.case_ids if (body and body.case_ids is not None) else None
    target_pw_config = (
        body.playwright_config.model_dump(by_alias=False)
        if (body and body.playwright_config is not None)
        else None
    )

    try:
        new_run = await svc.clone_for_rerun(
            src,
            user_id=ctx.user_id,
            failed_only=is_failed_only,
            case_ids=target_case_ids,
            playwright_config=target_pw_config,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    job_id = await dispatch_run(
        mode=get_settings().mode, arq=arq, run_id=new_run.id, queue_name=_RUNS_QUEUE
    )
    if job_id is not None:
        await svc.attach_arq_job_id(new_run.id, job_id)
    await session.commit()
    await session.refresh(new_run)
    return RunPublic.model_validate(new_run)
