"""Run 仓储：带过滤的 keyset 列表 + 摘要/步骤/产物加载器。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import func, select, update
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_db.models.run import Artifact, Run, RunStep
from divine_db.public_id import set_workspace_id
from divine_db.repositories.base import AsyncRepository
from divine_shared.domain.enums import RunStatus, RunTrigger, StepOutcome

if TYPE_CHECKING:
    from collections.abc import Sequence


class RunCreate(BaseModel):
    project_id: str
    name: str
    trigger: RunTrigger
    # 可选：由 ``before_insert`` 监听器从按工作区的 ``R``
    # 序列填充（divine_db.public_id）。
    public_id: str | None = None
    branch: str | None = None
    commit_sha: str | None = None
    env: str = "staging"
    status: RunStatus = RunStatus.QUEUED
    metadata_json: dict[str, object] | None = None


class RunUpdate(BaseModel):
    status: RunStatus | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = None
    total_steps: int | None = None
    passed_steps: int | None = None
    failed_steps: int | None = None
    metadata_json: dict[str, object] | None = None


class RunSummary(BaseModel):
    """由实时 ``run_steps`` 行推导出的步骤结果计数器。

    由 :meth:`RunRepo.get_with_summary` 与 ``Run`` 行一并返回，于是
    读路径保持无变更 —— ORM 实例上的反规范化计数器
    保持不动，只有重算的值流出。

    """

    total_steps: int
    passed_steps: int
    failed_steps: int
    duration_ms: int | None = None


class RunRepo(AsyncRepository[Run, RunCreate, RunUpdate]):
    model = Run

    async def lock_gate_project(self, workspace_id: str, suite_id: str) -> str | None:
        """在同一事务里串行化门禁的检查与入队。普通测试集不参与门禁去重。"""
        suite_project = (
            select(Suite.project_id)
            .where(Suite.id == suite_id, Suite.deleted_at.is_(None))
            .scalar_subquery()
        )
        filters = (
            Project.workspace_id == workspace_id,
            Project.deleted_at.is_(None),
            Project.id == suite_project,
            Project.gating_suite_id == suite_id,
        )
        if self.session.get_bind().dialect.name == "sqlite":
            # SQLite 忽略 FOR UPDATE。以不改变时间戳的写操作取得事务写锁。
            return await self.session.scalar(
                update(Project)
                .where(*filters)
                .values(updated_at=Project.updated_at)
                .returning(Project.id)
            )
        project_id: str | None = await self.session.scalar(
            select(Project.id).where(*filters).with_for_update()
        )
        return project_id

    async def latest_suite_run(
        self, project_id: str, suite_id: str, *, active_only: bool = False
    ) -> Run | None:
        """仅取整套执行。SQLite 时间戳精度为秒。同秒按递增的 R-N 消歧。"""
        stmt = select(Run).where(
            Run.project_id == project_id,
            Run.metadata_json["suite_id"].as_string() == suite_id,
        )
        if active_only:
            stmt = stmt.where(Run.status.in_((RunStatus.QUEUED, RunStatus.RUNNING)))
        latest: Run | None = await self.session.scalar(
            stmt.order_by(
                Run.created_at.desc(), func.length(Run.public_id).desc(), Run.public_id.desc()
            ).limit(1)
        )
        return latest

    async def gate_step_results(self, run_id: str) -> Sequence[tuple[str, int, StepOutcome]]:
        """只读门禁判定所需的列。避免获取所有日志和状态快照。"""
        stmt = (
            select(RunStep.case_id, RunStep.step_order, RunStep.outcome)
            .where(RunStep.run_id == run_id)
            .order_by(RunStep.step_order)
        )
        return (await self.session.execute(stmt)).tuples().all()

    async def create(  # type: ignore[override]
        self, dto: RunCreate, *, workspace_id: str
    ) -> Run:
        """创建执行，把 ``public_id`` 交给 ``before_insert`` 监听器。

        关于这个 LSP 覆写的理由见 :meth:`TestCaseRepo.create`。

        """
        row = Run(**dto.model_dump(exclude_unset=True), workspace_id=workspace_id)
        set_workspace_id(row, workspace_id)
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_by_project(
        self,
        project_id: str,
        *,
        status: RunStatus | None = None,
        branch: str | None = None,
        env: str | None = None,
        cursor: tuple[datetime, str] | None = None,
        limit: int = 20,
    ) -> tuple[Sequence[Run], tuple[datetime, str] | None]:
        stmt = select(Run).where(Run.project_id == project_id)
        if status is not None:
            stmt = stmt.where(Run.status == status)
        if branch is not None:
            stmt = stmt.where(Run.branch == branch)
        if env is not None:
            stmt = stmt.where(Run.env == env)
        if cursor is not None:
            cursor_ts, cursor_id = cursor
            stmt = stmt.where(
                (Run.created_at < cursor_ts)
                | ((Run.created_at == cursor_ts) & (Run.id < cursor_id))
            )
        stmt = stmt.order_by(Run.created_at.desc(), Run.id.desc()).limit(limit + 1)

        rows = list((await self.session.scalars(stmt)).all())
        return self._paginate(rows, limit)

    async def get_with_summary(self, run_id: str) -> tuple[Run, RunSummary] | None:
        """返回 ``(run, summary)``，计数器由实时 RunSteps 推导。

        ``Run`` 上的反规范化计数器在执行完成后才是权威的，
        但对执行中的运行，我们从实时 ``run_steps`` 行重算，使
        摘要始终与实际步骤结果一致。为避免在读路径上
        改动被追踪的 ORM 状态（很脆弱 —— 请求生命周期里
        任何 flush 都会把重算结果持久化），计数器放在单独的
        :class:`RunSummary` dataclass 中返回，
        ``Run`` 实例保持不动。

        """
        run = await self.get_by_id(run_id)
        if run is None:
            return None
        steps = list(
            (await self.session.scalars(select(RunStep).where(RunStep.run_id == run_id))).all()
        )
        total = (
            run.total_steps if run.total_steps is not None and run.total_steps > 0 else len(steps)
        )
        summary = RunSummary(
            total_steps=max(total, len(steps)),
            passed_steps=sum(1 for s in steps if s.outcome == StepOutcome.PASS),
            failed_steps=sum(
                1 for s in steps if s.outcome in (StepOutcome.FAIL, StepOutcome.ERROR)
            ),
            duration_ms=run.duration_ms,
        )
        return run, summary

    async def resolve_id(self, run_id: str, workspace_id: str) -> str | None:
        """把运行引用解析为它的内部 id。

        Web 路由用按工作区的 ``public_id``（例如 ``R-1004``），
        但每个 ``run_steps``/产物查询都以内部 id 为键。两者都
        接受：先试内部 id，再回退到
        ``(workspace_id, public_id)``。两者都不匹配时返回 ``None``。

        """
        if await self.get_by_id(run_id) is not None:
            return run_id
        resolved: str | None = await self.session.scalar(
            select(Run.id).where(Run.workspace_id == workspace_id, Run.public_id == run_id)
        )
        return resolved

    async def latest_by_projects(self, project_ids: Sequence[str]) -> dict[str, Run]:
        """把项目 id 映射到其最新一次执行，一次窗口查询（不逐项目循环）。"""
        if not project_ids:
            return {}
        rank = (
            func.row_number()
            .over(partition_by=Run.project_id, order_by=(Run.created_at.desc(), Run.id.desc()))
            .label("rank")
        )
        ranked = select(Run.id, rank).where(Run.project_id.in_(project_ids)).subquery()
        stmt = select(Run).join(ranked, ranked.c.id == Run.id).where(ranked.c.rank == 1)
        return {run.project_id: run for run in (await self.session.scalars(stmt)).all()}

    async def list_failed_by_workspace(
        self,
        workspace_id: str,
        *,
        triggers: Sequence[RunTrigger],
        limit: int = 10,
    ) -> Sequence[Run]:
        """``triggers`` 中最新的 FAIL/ERROR 执行，供 Inbox 聚合器使用。

        支撑 ``DEPLOY_GATE_FAIL``（CI 触发）与 ``MANUAL_RUN_FAIL``
        （人工触发）卡片。``Run.workspace_id`` 反规范化在
        行上（见 ``set_workspace_id``），所以这里不需要 join ``Project``。

        """
        stmt = (
            select(Run)
            .where(
                Run.workspace_id == workspace_id,
                Run.trigger.in_(triggers),
                Run.status.in_((RunStatus.FAIL, RunStatus.ERROR)),
            )
            .order_by(Run.completed_at.desc().nulls_last(), Run.created_at.desc())
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all()

    async def list_since(self, project_id: str, since: datetime) -> Sequence[Run]:
        """某项目在 ``since`` 之后（含）创建的全部执行（分析窗口）。"""
        stmt = (
            select(Run)
            .where(Run.project_id == project_id, Run.created_at >= since)
            .order_by(Run.created_at.asc())
        )
        return (await self.session.scalars(stmt)).all()

    async def heatmap_cells(
        self, project_id: str, since: datetime
    ) -> Sequence[tuple[datetime, int, int]]:
        """按 ``(day, hour)`` 分组的自 ``since`` 以来的执行计数（docs/API.md §3.8）。

        返回 ``(day_truncated, hour_of_day, count)`` 行，升序。
        在 Python 中分桶使查询保持引擎无关：``date_trunc`` 只有
        Postgres 有，在 SQLite（LOCAL/ZERO 默认后端）上
        会抛 ``no such function``（500）。

        """
        stmt = select(Run.created_at).where(Run.project_id == project_id, Run.created_at >= since)
        created_ats = (await self.session.execute(stmt)).scalars().all()
        counts: dict[tuple[datetime, int], int] = {}
        for created in created_ats:
            day = created.replace(hour=0, minute=0, second=0, microsecond=0)
            key = (day, created.hour)
            counts[key] = counts.get(key, 0) + 1
        return sorted(
            ((day, hour, count) for (day, hour), count in counts.items()),
            key=lambda row: (row[0], row[1]),
        )

    async def get_steps(self, run_id: str) -> Sequence[RunStep]:
        stmt = select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.step_order.asc())
        return (await self.session.scalars(stmt)).all()

    async def get_steps_with_case_public_id(
        self, run_id: str
    ) -> Sequence[tuple[RunStep, str, str, str]]:
        """按 ``step_order`` 排列的执行步骤，带每个步骤用例的 ``(public_id, name, title)``。

        ``title`` 是人类展示标题（docs/DATA_MODEL.md §3.4）；``name``
        作为历史技术键保留在元组里以保持兼容。

        """
        stmt = (
            select(RunStep, TestCase.public_id, TestCase.name, TestCase.title)
            .join(TestCase, TestCase.id == RunStep.case_id)
            .where(RunStep.run_id == run_id)
            .order_by(RunStep.step_order.asc())
        )
        return [
            (step, public_id, name, title)
            for step, public_id, name, title in (await self.session.execute(stmt)).all()
        ]

    async def get_artifacts(self, run_id: str) -> Sequence[Artifact]:
        stmt = (
            select(Artifact)
            .join(RunStep, RunStep.id == Artifact.run_step_id)
            .where(RunStep.run_id == run_id)
            .order_by(Artifact.created_at.asc(), Artifact.id.asc())
        )
        return (await self.session.scalars(stmt)).all()

    async def summary_for_workspace(self, workspace_id: str) -> dict[str, int]:
        """Runs 摘要栏的聚合计数器（docs/API.md §3.5）。

        返回以 ``RunStatus`` 值（例如 ``"PASS"``）为键的 dict，
        外加合成键 ``"avg_duration_ms"`` 与 ``"today"``。按状态计数 + 平均时长
        用一次分组聚合查询；第二次查询
        限定按天计数。两个查询都 join ``projects`` 以强制
        工作区作用域（执行只有 ``project_id``）。

        """
        per_status_stmt = (
            select(
                Run.status,
                func.count().label("n"),
                func.avg(Run.duration_ms).label("avg_ms"),
            )
            .join(Project, Project.id == Run.project_id)
            .where(Project.workspace_id == workspace_id)
            .group_by(Run.status)
        )
        result = await self.session.execute(per_status_stmt)
        counts: dict[str, int] = {}
        total_ms = 0
        total_n = 0
        for row in result.all():
            status_value = row.status.value if hasattr(row.status, "value") else str(row.status)
            counts[status_value] = int(row.n)
            if row.avg_ms is not None:
                total_ms += int(float(row.avg_ms) * int(row.n))
                total_n += int(row.n)
        counts["avg_duration_ms"] = total_ms // total_n if total_n else 0

        today_start = datetime.now(tz=UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        today_stmt = (
            select(func.count())
            .select_from(Run)
            .join(Project, Project.id == Run.project_id)
            .where(Project.workspace_id == workspace_id, Run.created_at >= today_start)
        )
        today_count = await self.session.scalar(today_stmt)
        counts["today"] = int(today_count or 0)
        return counts

    async def get_with_selection(
        self, run_id: str
    ) -> tuple[Run | None, list[tuple[str, int, TestStep]]]:
        """返回该执行以及有序的 ``(case_id, step_order, TestStep)`` 选择集。

        用例集合来自 ``RunService.create_run`` 校验并持久化在
        ``runs.metadata_json["selection"]`` 中的选择 —— 于是跑一个用例
        就只跑那个用例，而不是整个项目。在该载荷存在之前创建的
        执行（或元数据丢了它的）回退到旧的隐式集合：
        该执行所属项目里的每个活跃用例。

        排序始终是 ``(suite.order, case.created_at, case.id, step.order)``，
        而 ``step_order`` 是按执行的计数器（在选择集内所有步骤上从 0 起），
        于是编排器即使步骤跨多个用例，也能用稳定的单调位置
        索引事件 / RunStep 行。目前仍没有
        一等的 ``run_cases`` 关联表 —— 那是 M2。

        """
        run = await self.get_by_id(run_id)
        if run is None:
            return None, []
        metadata = run.metadata_json if isinstance(run.metadata_json, dict) else {}
        raw_selection = metadata.get("selection")
        case_ids = (
            [
                item["case_id"]
                for item in raw_selection
                if isinstance(item, dict) and isinstance(item.get("case_id"), str)
            ]
            if isinstance(raw_selection, list)
            else []
        )
        stmt = (
            select(TestCase.id, TestStep)
            .join(Suite, Suite.id == TestCase.suite_id)
            .join(TestStep, TestStep.case_id == TestCase.id)
            .where(
                Suite.project_id == run.project_id,
                TestCase.deleted_at.is_(None),
            )
            .order_by(
                Suite.order.asc(),
                TestCase.created_at.asc(),
                TestCase.id.asc(),
                TestStep.order.asc(),
            )
        )
        if case_ids:
            stmt = stmt.where(TestCase.id.in_(case_ids))
        rows = list((await self.session.execute(stmt)).all())
        if case_ids:
            case_order = {cid: idx for idx, cid in enumerate(case_ids)}
            rows.sort(key=lambda r: (case_order.get(r[0], 999999), r[1].order))
        selection: list[tuple[str, int, TestStep]] = [
            (case_id, idx, step) for idx, (case_id, step) in enumerate(rows)
        ]
        return run, selection

    async def update_status(
        self,
        run_id: str,
        status: RunStatus,
        *,
        started_at: datetime | None = None,
        completed_at: datetime | None = None,
        duration_ms: int | None = None,
        total_steps: int | None = None,
        passed_steps: int | None = None,
        failed_steps: int | None = None,
    ) -> Run | None:
        """就地更新状态 + 计数器，供执行器编排器使用。

        每个可选字段仅在提供时应用，于是 runner 可以
        在 ``RUNNING`` 时调用一次，在终态时再调用一次
        （completed_at + duration + 计数器），而不必我们
        重载 :class:`RunUpdate`。

        """
        run = await self.get_by_id(run_id)
        if run is None:
            return None
        # 不要把 CANCELLED 改回 RUNNING
        if run.status == RunStatus.CANCELLED and status == RunStatus.RUNNING:
            pass
        else:
            run.status = status
        if started_at is not None:
            run.started_at = started_at
        if completed_at is not None:
            run.completed_at = completed_at
        if duration_ms is not None:
            run.duration_ms = duration_ms
        if total_steps is not None:
            run.total_steps = total_steps
        if passed_steps is not None:
            run.passed_steps = passed_steps
        if failed_steps is not None:
            run.failed_steps = failed_steps
        run.updated_at = datetime.now(UTC)
        await self.session.flush()
        return run

    async def reconcile_interrupted_runs(
        self,
        *,
        reason: str = "Run interrupted: process terminated or restarted unexpectedly",
    ) -> list[Run]:
        """在进程/服务启动时把任何进行中的 RUNNING 执行标为 ERROR。"""
        stmt = select(Run).where(Run.status == RunStatus.RUNNING)
        running_runs = (await self.session.scalars(stmt)).all()
        now = datetime.now(UTC)
        reconciled: list[Run] = []
        for r in running_runs:
            r.status = RunStatus.ERROR
            r.completed_at = now
            metadata = dict(r.metadata_json) if r.metadata_json else {}
            metadata["error"] = reason
            metadata["interrupted"] = True
            r.metadata_json = metadata
            reconciled.append(r)
        if reconciled:
            await self.session.flush()
        return reconciled

    async def reconcile_stale_runs(
        self,
        *,
        timeout_seconds: int = 1800,
        now: datetime | None = None,
        reason: str = "Run timed out: no heartbeat or progress update received",
    ) -> list[Run]:
        """找出超时阈值之后仍卡在 RUNNING 状态的执行，并把它们转为 ERROR。"""
        ts = now or datetime.now(UTC)
        cutoff = ts - timedelta(seconds=timeout_seconds)
        stmt = select(Run).where(
            Run.status == RunStatus.RUNNING,
            (Run.updated_at < cutoff) | (Run.updated_at.is_(None) & (Run.created_at < cutoff)),
        )
        stale_runs = (await self.session.scalars(stmt)).all()
        reconciled: list[Run] = []
        for r in stale_runs:
            r.status = RunStatus.ERROR
            r.completed_at = ts
            metadata = dict(r.metadata_json) if r.metadata_json else {}
            metadata["error"] = reason
            metadata["interrupted"] = True
            r.metadata_json = metadata
            reconciled.append(r)
        if reconciled:
            await self.session.flush()
        return reconciled


class RunStepCreate(BaseModel):
    run_id: str
    case_id: str
    step_order: int
    outcome: StepOutcome
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = None
    stdout: str | None = None
    stderr: str | None = None
    error_message: str | None = None
    state_snapshot: dict[str, object] | None = None


class RunStepUpdate(BaseModel):
    outcome: StepOutcome | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = None
    stdout: str | None = None
    stderr: str | None = None
    error_message: str | None = None
    state_snapshot: dict[str, object] | None = None


class RunStepRepo(AsyncRepository[RunStep, RunStepCreate, RunStepUpdate]):
    """编排器在每次派发后使用的按步骤行写入器。"""

    model = RunStep

    async def create_step(
        self,
        *,
        run_id: str,
        case_id: str,
        step_order: int,
        outcome: StepOutcome,
        started_at: datetime | None,
        completed_at: datetime | None,
        duration_ms: int | None,
        stdout: str | None,
        stderr: str | None,
        error_message: str | None,
        state_snapshot: dict[str, object] | None = None,
    ) -> RunStep:
        """插入一行 ``run_steps`` 并返回它。

        命名为 ``create_step`` 是为了不遮蔽 :meth:`AsyncRepository.create`
        —— 编排器为顺手起见传扁平关键字参数（无 DTO）。
        ``state_snapshot`` 是为 M5-1 回放捕获的规范化 MCP 输出。

        """
        row = RunStep(
            run_id=run_id,
            case_id=case_id,
            step_order=step_order,
            outcome=outcome,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            stdout=stdout,
            stderr=stderr,
            error_message=error_message,
            state_snapshot=state_snapshot,
        )
        self.session.add(row)
        await self.session.flush()
        return row


class ArtifactCreate(BaseModel):
    run_step_id: str
    kind: str  # ArtifactKind 的取值；构造行时强制转换
    url: str
    size_bytes: int
    mime_type: str
    metadata_json: dict[str, object] | None = None


class ArtifactUpdate(BaseModel):
    url: str | None = None


class ArtifactRepo(AsyncRepository[Artifact, ArtifactCreate, ArtifactUpdate]):
    """上传流水线在每个步骤后使用的产物写入器。"""

    model = Artifact

    async def create_artifact(
        self,
        *,
        run_step_id: str,
        kind: str,
        url: str,
        size_bytes: int,
        mime_type: str,
        metadata: dict[str, object] | None,
    ) -> Artifact:
        """插入一行 ``artifacts`` 并返回它。"""
        from divine_shared.domain.enums import ArtifactKind

        row = Artifact(
            run_step_id=run_step_id,
            kind=ArtifactKind(kind) if isinstance(kind, str) else kind,
            url=url,
            size_bytes=size_bytes,
            mime_type=mime_type,
            metadata_json=metadata,
        )
        self.session.add(row)
        await self.session.flush()
        return row
