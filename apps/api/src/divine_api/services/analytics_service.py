"""AnalyticsService——项目级 KPI、覆盖率、不稳定检测、就绪度。

作用域：每个方法都先经 ``ProjectRepo`` 确认项目属于 ``ctx.workspace_id``；
跨工作区的项目 id 返回 ``None``。

不稳定规则（M1-26）
------------------
在 **Python 聚合**中实现（不是 SQL 窗口函数）。理由：
「某用例出现的最近 10 次执行」窗口是按用例的，且依赖
执行级排序与 ``run_steps`` 的连接；把它表达为一条可移植的
SQL 窗口、同时还要跨 SQLAlchemy + 模拟仓储的测试接缝，比下面这段
直白的 Python 遍历更别扭。仓储本就暴露 ``list_by_project``
（按最新优先排序）与 ``get_steps(run_id)``，因此我们就在进程内聚合。

按用例：从最近的执行中收集每次的执行结果（PASS=1、
FAIL=0、ERROR=0；SKIP/PENDING 忽略），最多保留该用例
出现的最近 10 次，计算总体方差，当
``variance > 0.2`` 且该用例在其中 ``>= 3`` 次执行中出现时标记为不稳定。
"""

from __future__ import annotations

import statistics
from typing import TYPE_CHECKING

from divine_db.repositories.defects import DefectRepo
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.requirements import RequirementRepo
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_shared.domain.enums import DefectStatus, RunStatus, Severity, StepOutcome
from divine_shared.schemas.responses import (
    CoverageOut,
    FlakyCaseOut,
    HeatmapCellOut,
    HeatmapOut,
    KpiOut,
    PassRateOut,
    ReadinessOut,
)

from divine_api.deps.scope import TenantContext

if TYPE_CHECKING:
    from divine_db.models.run import Run

# 每个不稳定窗口考察的最近执行数，以及 M1-26 的门槛。
FLAKY_WINDOW = 10
FLAKY_MIN_SAMPLES = 3
# 执行到达终态通过/失败状态时，才计入通过率。
_TERMINAL_PASS = RunStatus.PASS
_TERMINAL_FAIL = {RunStatus.FAIL, RunStatus.ERROR}


def _outcome_to_int(outcome: StepOutcome) -> int | None:
    """PASS -> 1，FAIL/ERROR -> 0，SKIP/PENDING -> None（方差计算中忽略）。"""
    if outcome is StepOutcome.PASS:
        return 1
    if outcome in (StepOutcome.FAIL, StepOutcome.ERROR):
        return 0
    return None


class AnalyticsService:
    def __init__(
        self,
        ctx: TenantContext,
        run_repo: RunRepo,
        project_repo: ProjectRepo,
        requirement_repo: RequirementRepo,
        test_case_repo: TestCaseRepo,
        defect_repo: DefectRepo,
    ) -> None:
        self._ctx = ctx
        self._run_repo = run_repo
        self._project_repo = project_repo
        self._requirement_repo = requirement_repo
        self._test_case_repo = test_case_repo
        self._defect_repo = defect_repo

    async def _project_in_scope(self, project_id: str) -> bool:
        project = await self._project_repo.get_by_id(project_id)
        return project is not None and project.workspace_id == self._ctx.workspace_id

    async def _recent_runs(self, project_id: str) -> list[Run]:
        rows, _ = await self._run_repo.list_by_project(project_id, limit=FLAKY_WINDOW)
        return list(rows)

    async def pass_rate(self, project_id: str, period: str = "30d") -> PassRateOut | None:
        if not await self._project_in_scope(project_id):
            return None
        runs = await self._recent_runs(project_id)
        terminal = [r for r in runs if r.status is _TERMINAL_PASS or r.status in _TERMINAL_FAIL]
        passed = sum(1 for r in terminal if r.status is _TERMINAL_PASS)
        rate = passed / len(terminal) if terminal else 0.0
        return PassRateOut(
            project_id=project_id, period=period, pass_rate=rate, sample_size=len(terminal)
        )

    async def coverage(self, project_id: str) -> CoverageOut | None:
        if not await self._project_in_scope(project_id):
            return None
        requirements = await self._requirement_repo.list_by_project(project_id)
        total = len(requirements)
        covered = 0
        for req in requirements:
            links = await self._requirement_repo.with_links(req.id)
            if links:
                covered += 1
        rate = covered / total if total else 0.0
        return CoverageOut(
            project_id=project_id,
            total_requirements=total,
            covered_requirements=covered,
            coverage_rate=rate,
        )

    async def kpis(self, project_id: str, period: str = "30d") -> KpiOut | None:
        if not await self._project_in_scope(project_id):
            return None
        pr = await self.pass_rate(project_id, period)
        defects, _ = await self._defect_repo.list_by_workspace(
            self._ctx.workspace_id, status=DefectStatus.OPEN, limit=FLAKY_WINDOW
        )
        runs = await self._recent_runs(project_id)
        return KpiOut(
            project_id=project_id,
            period=period,
            total_runs=len(runs),
            pass_rate=pr.pass_rate if pr else 0.0,
            total_cases=pr.sample_size if pr else 0,
            open_defects=len(defects),
        )

    async def flaky(self, project_id: str, min_rate: float = 0.2) -> list[FlakyCaseOut] | None:
        if not await self._project_in_scope(project_id):
            return None
        # Python 聚合（见模块 docstring）：按用例，给出它在最近
        # 出现的那些执行中的二元结果时间序列。
        outcomes_by_case = await self._binary_outcomes_by_case(project_id)
        # ``min_rate`` 是方差门槛（M1-26 默认 0.2）；值越高
        # 被判定为不稳定的范围越窄。
        flaky: list[FlakyCaseOut] = []
        for case_id, values in outcomes_by_case.items():
            window = values[:FLAKY_WINDOW]
            sample_size = len(window)
            if sample_size < FLAKY_MIN_SAMPLES:
                continue
            if statistics.pvariance(window) <= min_rate:
                continue
            flake_rate = 1.0 - (sum(window) / sample_size)  # 非通过所占比例
            case = await self._test_case_repo.get_by_id(case_id)
            public_id = case.public_id if case is not None else case_id
            flaky.append(
                FlakyCaseOut(
                    case_id=case_id,
                    public_id=public_id,
                    flake_rate=flake_rate,
                    sample_size=sample_size,
                )
            )
        return flaky

    async def _binary_outcomes_by_case(self, project_id: str) -> dict[str, list[int]]:
        """映射 case_id -> 最近执行上的时间序 PASS=1/FAIL=ERROR=0 列表。"""
        runs = await self._recent_runs(project_id)
        outcomes_by_case: dict[str, list[int]] = {}
        for run in runs:
            steps = await self._run_repo.get_steps(run.id)
            for step in steps:
                value = _outcome_to_int(step.outcome)
                if value is None:
                    continue
                outcomes_by_case.setdefault(step.case_id, []).append(value)
        return outcomes_by_case

    async def heatmap(self, project_id: str, period: str = "30d") -> HeatmapOut | None:
        if not await self._project_in_scope(project_id):
            return None
        runs = await self._recent_runs(project_id)
        outcomes_by_case: dict[str, list[StepOutcome]] = {}
        for run in runs:
            steps = await self._run_repo.get_steps(run.id)
            for step in steps:
                outcomes_by_case.setdefault(step.case_id, []).append(step.outcome)
        cells: list[HeatmapCellOut] = []
        for case_id, outcomes in outcomes_by_case.items():
            case = await self._test_case_repo.get_by_id(case_id)
            public_id = case.public_id if case is not None else case_id
            cells.append(HeatmapCellOut(case_id=case_id, public_id=public_id, outcomes=outcomes))
        return HeatmapOut(project_id=project_id, period=period, cells=cells)

    async def readiness(self, project_id: str) -> ReadinessOut | None:
        if not await self._project_in_scope(project_id):
            return None
        pr = await self.pass_rate(project_id)
        cov = await self.coverage(project_id)
        crit_defects, _ = await self._defect_repo.list_by_workspace(
            self._ctx.workspace_id,
            status=DefectStatus.OPEN,
            severity=Severity.CRITICAL,
            limit=FLAKY_WINDOW,
        )
        pass_rate_v = pr.pass_rate if pr else 0.0
        coverage_v = cov.coverage_rate if cov else 0.0
        open_critical = len(crit_defects)
        # M1a 的简单加权就绪度评分；正式模型按 API.md 落地。
        score = round((pass_rate_v * 0.6 + coverage_v * 0.4), 4)
        ready = score >= 0.8 and open_critical == 0
        return ReadinessOut(
            project_id=project_id,
            score=score,
            pass_rate=pass_rate_v,
            coverage_rate=coverage_v,
            open_critical_defects=open_critical,
            ready=ready,
        )
