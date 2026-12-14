r"""分析只读端点（docs/API.md §3.8）——项目作用域、确定性。

所有端点都先解析项目所属的工作区作用域（跨工作区返回 404）。
``period`` 查询参数由 :func:`_parse_period` 解析（``^(\d+)d$`` → 天数，否则
400）。就绪度是确定性评分（不用 LLM）：
``score = 100 - 10*open_critical - 5*open_high - 2*unlinked_requirements``，
并钳制到 ``[0, 100]``；每个未关闭的 CRITICAL 缺陷与每条未关联需求
各记一条阻塞项。已配置的门禁如无整套通过证据则另记阻塞项并置零。
不稳定用例复用 Task 4 的 ``AnalyticsService``。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.project import Project
from divine_db.repositories.defects import DefectRepo
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.requirements import RequirementRepo
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.suites import SuiteRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_shared.domain.enums import RunStatus, Severity, StepOutcome

from divine_api.auth.db import get_async_session
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.schemas.analytics import (
    CoverageOut,
    CoverageRequirementRow,
    CoverageSuiteRow,
    FlakyCaseOut,
    HeatmapCell,
    KpisOut,
    PassRatePoint,
    PassRateSeriesOut,
    ReadinessBlocker,
    ReadinessOut,
)
from divine_api.services.analytics_service import AnalyticsService

router = APIRouter(prefix="/api/v1", tags=["analytics"])

_PERIOD_RE = re.compile(r"^(\d+)d$")
_PASS = RunStatus.PASS
_FAIL = {RunStatus.FAIL, RunStatus.ERROR}


def _parse_period(period: str) -> timedelta:
    """解析 ``<n>d`` → ``timedelta(days=n)``；其他任何格式都抛 400。"""
    match = _PERIOD_RE.match(period)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"invalid period {period!r}: expected '<n>d' (e.g. 7d, 30d)",
        )
    return timedelta(days=int(match.group(1)))


async def _project_or_404(session: AsyncSession, project_id: str, workspace_id: str) -> Project:
    project = await ProjectRepo(session).get_by_id(project_id)
    if project is None or project.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    return project


@router.get("/analytics/kpis", response_model=KpisOut, response_model_by_alias=True)
async def analytics_kpis(
    project_id: str = Query(alias="projectId"),
    period: str = Query(default="7d"),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> KpisOut:
    """该时间窗口内的通过率、执行次数、平均耗时与未关闭缺陷数。"""
    await _project_or_404(session, project_id, ctx.workspace_id)
    since = datetime.now(tz=UTC) - _parse_period(period)
    runs = await RunRepo(session).list_since(project_id, since)
    terminal = [r for r in runs if r.status is _PASS or r.status in _FAIL]
    passed = sum(1 for r in terminal if r.status is _PASS)
    durations = [r.duration_ms for r in runs if r.duration_ms is not None]
    defects_open = await DefectRepo(session).count_open(ctx.workspace_id, project_id=project_id)
    return KpisOut(
        pass_rate=(passed / len(terminal)) if terminal else 0.0,
        run_count=len(runs),
        avg_duration_ms=(sum(durations) / len(durations)) if durations else 0.0,
        defects_open=defects_open,
    )


@router.get("/analytics/pass-rate", response_model=PassRateSeriesOut, response_model_by_alias=True)
async def analytics_pass_rate(
    project_id: str = Query(alias="projectId"),
    period: str = Query(default="30d"),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> PassRateSeriesOut:
    """该时间窗口内的每日通过率时间序列（按日期升序）。"""
    await _project_or_404(session, project_id, ctx.workspace_id)
    since = datetime.now(tz=UTC) - _parse_period(period)
    runs = await RunRepo(session).list_since(project_id, since)
    by_day: dict[str, tuple[int, int]] = {}  # 日期 -> (通过数, 终态数)
    total = 0
    for r in runs:
        if r.status is not _PASS and r.status not in _FAIL:
            continue
        total += 1
        day = r.created_at.date().isoformat()
        passed, terminal = by_day.get(day, (0, 0))
        by_day[day] = (passed + (1 if r.status is _PASS else 0), terminal + 1)
    series = [
        PassRatePoint(date=day, pass_rate=(passed / terminal) if terminal else 0.0)
        for day, (passed, terminal) in sorted(by_day.items())
    ]
    return PassRateSeriesOut(series=series, total=total)


@router.get("/analytics/coverage", response_model=CoverageOut, response_model_by_alias=True)
async def analytics_coverage(
    project_id: str = Query(alias="projectId"),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> CoverageOut:
    """按测试集统计的覆盖率（含需求关联的用例）+ 按需求统计的覆盖率。"""
    await _project_or_404(session, project_id, ctx.workspace_id)
    suite_repo = SuiteRepo(session)
    suites = await suite_repo.list_by_project(project_id)
    suite_ids = [s.id for s in suites]
    totals = await suite_repo.case_counts(suite_ids)
    covered = await suite_repo.covered_case_counts(suite_ids)
    by_suite = [
        CoverageSuiteRow(
            suite_id=s.id,
            name=s.name,
            total=totals.get(s.id, 0),
            covered=covered.get(s.id, 0),
            coverage=(covered.get(s.id, 0) / totals[s.id]) if totals.get(s.id) else 0.0,
        )
        for s in suites
    ]

    req_repo = RequirementRepo(session)
    requirements = await req_repo.list_by_project(project_id)
    link_counts = await req_repo.link_counts([r.id for r in requirements])
    by_requirement = [
        CoverageRequirementRow(
            requirement_id=r.public_id,
            total=link_counts.get(r.id, 0),
            covered=1 if link_counts.get(r.id, 0) > 0 else 0,
        )
        for r in requirements
    ]
    return CoverageOut(by_suite=by_suite, by_requirement=by_requirement)


@router.get("/analytics/flaky", response_model=list[FlakyCaseOut], response_model_by_alias=True)
async def analytics_flaky(
    project_id: str = Query(alias="projectId"),
    min_rate: float = Query(default=0.20, alias="minRate"),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> list[FlakyCaseOut]:
    """高于 ``minRate`` 的不稳定用例（复用 Task 4 AnalyticsService 的判定规则）。"""
    await _project_or_404(session, project_id, ctx.workspace_id)
    service = AnalyticsService(
        ctx,
        RunRepo(session),
        ProjectRepo(session),
        RequirementRepo(session),
        TestCaseRepo(session),
        DefectRepo(session),
    )
    flaky = await service.flaky(project_id, min_rate=min_rate)
    rows = flaky or []
    return [
        FlakyCaseOut(
            case_id=f.case_id,
            public_id=f.public_id,
            flake_rate=f.flake_rate,
            sample_size=f.sample_size,
        )
        for f in rows
    ]


@router.get("/analytics/heatmap", response_model=list[HeatmapCell])
async def analytics_heatmap(
    project_id: str = Query(alias="projectId"),
    days: int | None = Query(default=None, ge=1, le=365),
    period: str = Query(default="14d"),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> list[HeatmapCell]:
    """该时间窗口内的执行次数网格（日 × 小时）（docs/API.md §3.8）。

    接受 ``days=<n>``（Web 客户端发送的参数）或 ``period=<n>d``；两者
    同时存在时以 ``days`` 为准。
    """
    await _project_or_404(session, project_id, ctx.workspace_id)
    window = timedelta(days=days) if days is not None else _parse_period(period)
    since = datetime.now(tz=UTC) - window
    cells = await RunRepo(session).heatmap_cells(project_id, since)
    return [HeatmapCell(day=day, hour=hour, count=count) for day, hour, count in cells]


async def _gate_status(session: AsyncSession, project: Project) -> str:
    """只看本项目当前门禁的最新整套执行。不以单例运行或汇总计数代替结果。"""
    suite_id = project.gating_suite_id
    if not suite_id:
        return "NOT_CONFIGURED"
    suites = SuiteRepo(session)
    suite = await suites.get_active_by_id(suite_id)
    if suite is None or suite.project_id != project.id or project.deleted_at is not None:
        return "UNAVAILABLE"
    counts = await suites.gate_step_counts(suite_id)
    if not counts:
        return "EMPTY"
    if not all(counts.values()):
        return "NO_STEPS"

    runs = RunRepo(session)
    latest = await runs.latest_suite_run(project.id, suite_id)
    if latest is None:
        return "NOT_RUN"
    if latest.status in (RunStatus.QUEUED, RunStatus.RUNNING):
        return latest.status.value
    metadata = latest.metadata_json or {}
    selection = metadata.get("selection")
    if not isinstance(selection, list) or not all(isinstance(item, dict) for item in selection):
        return "INCOMPLETE"
    if [item.get("case_id") for item in selection] != list(counts):
        return "NOT_RUN"
    digests = metadata.get("gate_case_digests_v1")
    if digests is not None and digests != await suites.current_gate_digests(suite_id):
        return "NOT_RUN"
    if latest.status is not RunStatus.PASS:
        return latest.status.value

    total = sum(counts.values())
    if (
        latest.total_steps != total
        or latest.passed_steps != total
        or latest.failed_steps
        or any(item.get("selected_step_ids") is not None for item in selection)
    ):
        return "INCOMPLETE"
    # 执行器的 step_order 是从零开始的全套序号。逐条确认用例归属和结果。
    # 防止重复记录、跳过步骤或只跑部分用例却被汇总字段标作通过。
    steps = await runs.gate_step_results(latest.id)
    expected = [case_id for case_id, n in counts.items() for _ in range(n)]
    if len(steps) != total or any(
        case_id != expected[i] or order != i or outcome != StepOutcome.PASS
        for i, (case_id, order, outcome) in enumerate(steps)
    ):
        return "INCOMPLETE"
    # 旧执行没有版本证据时保留历史结果。当前测试集须重新执行。
    if not isinstance(digests, dict) or set(digests) != set(counts):
        return "NOT_RUN"
    return "PASS"


@router.get("/analytics/readiness", response_model=ReadinessOut)
async def analytics_readiness(
    project_id: str = Query(alias="projectId"),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> ReadinessOut:
    """确定性的发布就绪度评分 + 阻塞项列表（不用 LLM）。"""
    project = await _project_or_404(session, project_id, ctx.workspace_id)
    defect_repo = DefectRepo(session)
    open_critical = await defect_repo.list_open_by_severity(ctx.workspace_id, Severity.CRITICAL)
    open_high = await defect_repo.count_open(ctx.workspace_id, severity=Severity.HIGH)

    req_repo = RequirementRepo(session)
    requirements = await req_repo.list_by_project(project_id)
    link_counts = await req_repo.link_counts([r.id for r in requirements])
    unlinked = [r for r in requirements if link_counts.get(r.id, 0) == 0]

    raw = 100 - (10 * len(open_critical)) - (5 * open_high) - (2 * len(unlinked))
    score = max(0, min(100, raw))

    blockers: list[ReadinessBlocker] = []
    for defect in open_critical:
        blockers.append(
            ReadinessBlocker(
                type="open_critical_defect",
                message=f"Open CRITICAL defect {defect.public_id}: {defect.title}",
                ref=defect.public_id,
            )
        )
    for req in unlinked:
        blockers.append(
            ReadinessBlocker(
                type="unlinked_requirement",
                message=f"Requirement {req.public_id} has no linked test case",
                ref=req.public_id,
            )
        )
    gate_status = await _gate_status(session, project)
    if gate_status not in ("NOT_CONFIGURED", "PASS"):
        blockers.append(
            ReadinessBlocker(
                type="gating_suite",
                message=f"门禁测试集尚未通过 ({gate_status})",
                ref=project.gating_suite_id,
            )
        )
        score = 0
    return ReadinessOut(score=score, blockers=blockers, gate_status=gate_status)
