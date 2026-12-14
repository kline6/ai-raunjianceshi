"""摄取服务——持久化生命周期发布的用例 + 增量执行。

方案 A（REST 摄取）：``divine test`` 生命周期已执行完测试；
本服务把结果写入 TCM，使 Web 应用能渲染它们。
它从不入队 ARQ。用例导入按 suite/slug 幂等；
增量执行追加按 run/case 幂等。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project
from divine_db.models.run import Run, RunStep
from divine_db.models.run_step_log import RunStepLog
from divine_db.models.test_strategy import TestStrategy
from divine_db.repositories.run_step_logs import RunStepLogRepo
from divine_db.repositories.runs import (
    ArtifactRepo,
    RunCreate,
    RunRepo,
    RunStepRepo,
    RunUpdate,
)
from divine_db.repositories.suites import SuiteCreate, SuiteRepo
from divine_db.repositories.test_cases import TestCaseCreate, TestCaseRepo, TestCaseUpdate
from divine_shared.domain.enums import (
    CaseSource,
    CaseStatus,
    Priority,
    RunStatus,
    RunTrigger,
    StepOutcome,
    TargetKind,
)
from divine_shared.text import derive_slug, derive_title

from divine_api.schemas.ingest import (
    BulkImportBody,
    BulkImportResult,
    ImportedCase,
    IngestArtifact,
    IngestResult,
    IngestStep,
    ProjectCandidate,
    ResolveProjectBody,
    ResolveProjectResult,
    RunIngestBody,
    RunIngestResult,
)

_OUTCOME = {
    "PASSED": StepOutcome.PASS,
    "FAILED": StepOutcome.FAIL,
    "SKIPPED": StepOutcome.SKIP,
    "ERROR": StepOutcome.ERROR,
}


def _priority(value: str) -> Priority:
    try:
        return Priority(value)
    except ValueError:
        return Priority.P2


def _source(value: str | None) -> CaseSource:
    """把发布方声明的来源映射到枚举。生命周期 / MCP 发布方
        发 "MCP"；通用导入省略它。未知值降级为 IMPORT。
    """
    if value is None:
        return CaseSource.IMPORT
    try:
        return CaseSource(value)
    except ValueError:
        return CaseSource.IMPORT


def _sanitize_automation_code(code: str | None) -> str | None:
    """剥掉早于环境变量注入的生命周期客户端内联输出的凭证。"""
    if code is None:
        return None
    lines = code.splitlines(keepends=True)
    replaced = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("USERNAME =") and "os.environ" not in stripped:
            lines[index] = 'USERNAME = os.environ.get("DIVINE_TEST_USERNAME", "")\n'
            replaced = True
        elif stripped.startswith("PASSWORD =") and "os.environ" not in stripped:
            lines[index] = 'PASSWORD = os.environ.get("DIVINE_TEST_PASSWORD", "")\n'
            replaced = True
    if replaced and not any(line.strip() == "import os" for line in lines):
        lines.insert(0, "import os\n")
    return "".join(lines)


def _now() -> datetime:
    return datetime.now(tz=UTC)


def _project_candidates(rows: Sequence[Project]) -> list[ProjectCandidate]:
    return [ProjectCandidate(id=row.id, slug=row.slug, name=row.name) for row in rows]


class ProjectNotFoundError(Exception):
    """显式 projectId 在调用方工作区中不存在。

        路由把它映射为 404（绝不 403），使调用方无法探测
        其他工作区中存在哪些项目 id。
    """

    def __init__(self, project_id: str) -> None:
        super().__init__(f"project not found in workspace: {project_id}")
        self.project_id = project_id


class RunNotFoundError(Exception):
    """增量摄取执行缺失或在调用方工作区之外。"""

    def __init__(self, run_id: str) -> None:
        super().__init__(f"run not found in workspace: {run_id}")
        self.run_id = run_id


async def _ensure_project(
    session: AsyncSession,
    *,
    workspace_id: str,
    project_id: str,
    project_slug: str,
    project_name: str,
) -> str:
    """解析目标项目：显式 id 优先；否则按 slug 查找或创建。

        面向发布方（API 密钥）的路径——镜像 ``_ensure_suite`` 的幂等
        查找或创建，使黑盒 / 生命周期执行能发布进一个
        全新工作区，而无需人工预先创建项目。创建时写审计。
    """
    from divine_db.audit import write_audit

    if project_id:
        stmt = select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace_id,
            Project.deleted_at.is_(None),
        )
        if (await session.scalars(stmt)).first() is None:
            raise ProjectNotFoundError(project_id)
        return project_id
    if not project_slug:
        raise ValueError("either projectId or projectSlug is required")
    stmt = select(Project).where(
        Project.workspace_id == workspace_id,
        Project.slug == project_slug,
        Project.deleted_at.is_(None),
    )
    existing = (await session.scalars(stmt)).first()
    if existing is not None:
        return existing.id
    row = Project(
        workspace_id=workspace_id,
        slug=project_slug[:64],
        name=(project_name or project_slug)[:120],
    )
    session.add(row)
    await session.flush()
    await write_audit(
        session,
        workspace_id=workspace_id,
        user_id=None,
        action="project.created",
        resource_type="project",
        resource_id=row.id,
        metadata={"slug": row.slug, "via": "ingest"},
    )
    return row.id


async def resolve_project(
    session: AsyncSession, *, workspace_id: str, body: ResolveProjectBody
) -> ResolveProjectResult:
    """面向发布方的绑定检查 + 修复（绝不创建任何东西）。

        - 显式 id 在工作区中存在 → ``valid``
        - id 缺失 / 过期，但恰好有一个活跃项目匹配该 slug 或
          （不区分大小写的）名称 → ``repaired``，带存活下来的 id
        - 其他情况 → ``missing``（歧义匹配列为候选，
          看到它们的客户端必须显式失败而不是猜；无
          候选则绑定已消失，客户端可按 slug 重新绑定）
    """
    from sqlalchemy import func
    from divine_db.models.project import Project

    if body.project_id:
        stmt = select(Project).where(
            Project.id == body.project_id,
            Project.workspace_id == workspace_id,
            Project.deleted_at.is_(None),
        )
        if (await session.scalars(stmt)).first() is not None:
            return ResolveProjectResult(status="valid", project_id=body.project_id, matched_by="id")

    for matched_by, cond in (
        ("slug", Project.slug == body.project_slug if body.project_slug else None),
        (
            "name",
            func.lower(Project.name) == body.project_name.lower() if body.project_name else None,
        ),
    ):
        if cond is None:
            continue
        stmt = select(Project).where(
            Project.workspace_id == workspace_id, Project.deleted_at.is_(None), cond
        )
        rows = list((await session.scalars(stmt)).all())
        if len(rows) == 1:
            return ResolveProjectResult(
                status="repaired", project_id=rows[0].id, matched_by=matched_by
            )
        if rows:
            return ResolveProjectResult(
                status="missing",
                candidates=_project_candidates(rows),
            )
    return ResolveProjectResult(status="missing")


async def _ensure_suite(session: AsyncSession, project_id: str, name: str) -> str:
    repo = SuiteRepo(session)
    for suite in await repo.list_by_project(project_id):
        if suite.name == name:
            return suite.id
    created = await repo.create(SuiteCreate(project_id=project_id, name=name))
    return created.id


async def _find_case(
    session: AsyncSession, suite_id: str, *, slug: str | None, name: str
) -> TestCase | None:
    """幂等键 = (suite, slug)，带 (suite, name) 回退。

        ``source_ref`` **不**唯一——两个用例可以指向同一端点
        （login-valid 与 login-invalid），因此用它匹配会把不同
        用例合并。slug/名称在生成的计划内唯一。名称回退
        覆盖 title/slug 拆分之前（迁移 0044）创建的行
        以及早于 ``slug`` 字段的发布方。
    """
    if slug:
        stmt = select(TestCase).where(
            TestCase.suite_id == suite_id,
            TestCase.slug == slug,
            TestCase.deleted_at.is_(None),
        )
        found = (await session.scalars(stmt)).first()
        if found is not None:
            return found
    if not name:
        return None
    stmt = select(TestCase).where(
        TestCase.suite_id == suite_id,
        TestCase.name == name,
        TestCase.deleted_at.is_(None),
    )
    return (await session.scalars(stmt)).first()


def _target(mode: str) -> tuple[TargetKind, str]:
    """发布方 `mode` 对应的目标种类与默认服务商。

        桌面测试集默认做屏幕级自动化；自带桥接
        （`slint-mcp`、`electron-mcp`）的应用经 `mcpProvider` 指定它，因为
        仅凭 mode 无法区分 Slint 窗口与 Electron 窗口。
    """
    if mode == "frontend":
        return TargetKind.FE_WEB, "playwright-mcp"
    if mode == "desktop":
        return TargetKind.FE_DESKTOP, "computer-use-mcp"
    return TargetKind.BE_REST, "api-http-mcp"


async def bulk_import_cases(
    session: AsyncSession, *, workspace_id: str, body: BulkImportBody
) -> BulkImportResult:
    project_id = await _ensure_project(
        session,
        workspace_id=workspace_id,
        project_id=body.project_id,
        project_slug=body.project_slug,
        project_name=body.project_name,
    )
    suite_id = await _ensure_suite(session, project_id, body.suite_name)
    case_repo = TestCaseRepo(session)
    target_kind, default_provider = _target(body.mode)
    mcp_provider = body.mcp_provider or default_provider
    imported: list[ImportedCase] = []
    strategy_ids = {case.strategy_id for case in body.cases if case.strategy_id}
    if strategy_ids:
        valid_strategy_ids = set(
            (
                await session.scalars(
                    select(TestStrategy.id).where(
                        TestStrategy.id.in_(strategy_ids),
                        TestStrategy.workspace_id == workspace_id,
                        TestStrategy.project_id == project_id,
                    )
                )
            ).all()
        )
        if valid_strategy_ids != strategy_ids:
            raise ValueError("strategyId must belong to the target project")

    for c in body.cases:
        gen_from: dict[str, object] = {
            "source_ref": c.source_ref,
            "category": c.category,
            "tags": list(c.tags),
            **({"strategy_ref": c.strategy_ref} if c.strategy_ref else {}),
        }
        # 服务端权威的 title/slug：优先取载荷中的显式字段，
        # 回退为从遗留 ``name`` 推导（docs/DATA_MODEL.md §3.4）。
        slug = c.slug or derive_slug(c.name)
        title = c.title or derive_title(c.name)
        existing = await _find_case(session, suite_id, slug=slug, name=c.name)
        if existing is not None:
            await case_repo.update(
                existing.id,
                TestCaseUpdate(
                    name=c.name,
                    title=title,
                    slug=slug,
                    description=c.description,
                    preconditions=c.preconditions,
                    source=_source(c.source),
                    automation_file_path=c.automation_file_path,
                    automation_code=_sanitize_automation_code(c.automation_code),
                    testing_approach=c.testing_approach,
                    test_level=c.test_level,
                    framework=c.framework,
                    strategy_id=c.strategy_id,
                    # 重新生成的用例又活了；只有 STALE 会翻回——
                    # 人工决定（DEPRECATED/ARCHIVED）绝不被覆盖。
                    status=(CaseStatus.ACTIVE if existing.status is CaseStatus.STALE else None),
                ),
            )
            await case_repo.delete_steps(existing.id)
            await case_repo.add_steps(
                existing.id, _steps(existing.id, c.steps, mcp_provider, target_kind)
            )
            imported.append(
                ImportedCase(
                    source_ref=c.source_ref,
                    case_id=existing.id,
                    public_id=existing.public_id,
                    created=False,
                )
            )
            continue

        case = await case_repo.create(
            TestCaseCreate(
                suite_id=suite_id,
                name=c.name,
                title=title,
                slug=slug,
                source=_source(c.source),
                priority=_priority(c.priority),
                description=c.description,
                preconditions=c.preconditions,
                generated_by=c.generated_by or "divine-lifecycle",
                generated_from=gen_from,
                automation_file_path=c.automation_file_path,
                automation_code=_sanitize_automation_code(c.automation_code),
                testing_approach=c.testing_approach,
                test_level=c.test_level,
                framework=c.framework,
                strategy_id=c.strategy_id,
            ),
            workspace_id=workspace_id,
        )
        await case_repo.add_steps(case.id, _steps(case.id, c.steps, mcp_provider, target_kind))
        imported.append(
            ImportedCase(
                source_ref=c.source_ref, case_id=case.id, public_id=case.public_id, created=True
            )
        )

    stale: list[str] = []
    if body.mark_stale:
        imported_ids = {i.case_id for i in imported}
        stmt = select(TestCase).where(
            TestCase.suite_id == suite_id,
            TestCase.deleted_at.is_(None),
            TestCase.source == CaseSource.MCP,
            TestCase.status.in_((CaseStatus.ACTIVE, CaseStatus.DRAFT)),
            TestCase.id.notin_(imported_ids),
        )
        for missing in (await session.scalars(stmt)).all():
            await case_repo.update(missing.id, TestCaseUpdate(status=CaseStatus.STALE))
            stale.append(missing.public_id)

    return BulkImportResult(
        suite_id=suite_id, project_id=project_id, imported=imported, stale=stale
    )


def _steps(
    case_id: str, steps: list[IngestStep], mcp_provider: str, target_kind: TargetKind
) -> list[TestStep]:
    return [
        TestStep(
            case_id=case_id,
            order=s.order,
            action=s.action,
            expected=s.expected,
            code=s.code,
            mcp_provider=mcp_provider,
            target_kind=target_kind,
        )
        for s in steps
    ]


async def _append_recorded_steps(
    *,
    result: IngestResult,
    case: TestCase,
    run: Run,
    now: datetime,
    step_seq: int,
    step_repo: RunStepRepo,
    artifact_repo: ArtifactRepo,
) -> tuple[int, str | None]:
    first_run_step_id: str | None = None
    for step in result.steps:
        step_seq += 1
        row = await step_repo.create_step(
            run_id=run.id,
            case_id=case.id,
            step_order=step_seq,
            outcome=_OUTCOME.get(step.outcome, StepOutcome.ERROR),
            started_at=None,
            completed_at=now,
            duration_ms=step.duration_ms,
            stdout=None,
            stderr=None,
            error_message=(result.error or None if step.outcome in ("FAILED", "ERROR") else None),
            state_snapshot={
                "type": step.type,
                "description": step.description,
                # Preserve external case wall time once, independently of step timing.
                **({"caseDurationMs": result.duration_ms} if first_run_step_id is None else {}),
                **(
                    {"failureKind": result.failure_kind}
                    if result.failure_kind and step.outcome in ("FAILED", "ERROR")
                    else {}
                ),
            },
        )
        if step.screenshot:
            await artifact_repo.create_artifact(
                run_step_id=row.id,
                kind="SCREENSHOT",
                url=step.screenshot,
                size_bytes=step.screenshot_size_bytes,
                mime_type="image/png",
                metadata=None,
            )
        if first_run_step_id is None:
            first_run_step_id = row.id
    return step_seq, first_run_step_id


def _nonblank_lines(value: str, level: str) -> list[tuple[str, str]]:
    return [(level, line) for line in value.splitlines() if line.strip()]


def _result_log_lines(result: IngestResult) -> list[tuple[str, str]]:
    lines = _nonblank_lines(result.stdout, "info")
    lines.extend(_nonblank_lines(result.stderr, "error"))
    if result.error and not result.stderr:
        lines.extend(_nonblank_lines(result.error, "error"))
    return lines


async def _append_result_logs(
    *,
    lines: Sequence[tuple[str, str]],
    run_id: str,
    run_step_id: str | None,
    log_seq: int,
    log_repo: RunStepLogRepo,
) -> int:
    for level, message in lines:
        log_seq += 1
        await log_repo.append(
            run_id=run_id,
            run_step_id=run_step_id,
            level=level,
            message=message,
            seq=log_seq,
        )
    return log_seq


async def _append_result_artifacts(
    *,
    artifacts: Sequence[IngestArtifact],
    run_step_id: str,
    artifact_repo: ArtifactRepo,
) -> None:
    for artifact in artifacts:
        await artifact_repo.create_artifact(
            run_step_id=run_step_id,
            kind=artifact.kind,
            url=artifact.url,
            size_bytes=artifact.size_bytes,
            mime_type=artifact.mime_type,
            metadata=None,
        )


async def ingest_run(
    session: AsyncSession, *, workspace_id: str, body: RunIngestBody
) -> RunIngestResult:
    project_id = await _ensure_project(
        session,
        workspace_id=workspace_id,
        project_id=body.project_id,
        project_slug=body.project_slug,
        project_name=body.project_name,
    )
    suite_id = await _ensure_suite(session, project_id, body.suite_name)
    run_repo = RunRepo(session)
    step_repo = RunStepRepo(session)
    artifact_repo = ArtifactRepo(session)
    case_repo = TestCaseRepo(session)
    log_repo = RunStepLogRepo(session)
    now = _now()
    if body.run_id:
        run = await session.scalar(
            select(Run).where(Run.id == body.run_id, Run.workspace_id == workspace_id)
        )
        if run is None or run.project_id != project_id:
            raise RunNotFoundError(body.run_id)
    else:
        run = await run_repo.create(
            RunCreate(
                project_id=project_id,
                name=body.name,
                trigger=RunTrigger.AGENT,
                env=body.env,
                branch=body.branch,
                commit_sha=body.commit_sha,
                status=RunStatus.RUNNING,
                metadata_json=(
                    {"coverage": body.coverage_summary}
                    if body.coverage_summary is not None
                    else None
                ),
            ),
            workspace_id=workspace_id,
        )
        run.started_at = now

    # 请求对每个发布方是顺序的，但每个请求都是独立的数据库
    # 事务。从持久化行恢复计数 / 顺序，使 SQLite 与
    # Postgres 行为一致，且进程重启不会重置顺序。
    passed = run.passed_steps
    failed = run.failed_steps
    total = run.total_steps
    total_ms = run.duration_ms or 0
    step_seq = int(
        await session.scalar(
            select(func.coalesce(func.max(RunStep.step_order), 0)).where(RunStep.run_id == run.id)
        )
        or 0
    )
    log_seq = int(
        await session.scalar(
            select(func.coalesce(func.max(RunStepLog.seq), 0)).where(RunStepLog.run_id == run.id)
        )
        or 0
    )
    seen_case_ids = set(
        (
            await session.scalars(
                select(RunStep.case_id).where(RunStep.run_id == run.id).distinct()
            )
        ).all()
    )

    for r in body.results:
        case = await _find_case(session, suite_id, slug=r.slug or None, name=r.name or "")
        if case is None:
            label = r.slug or r.name or "(unnamed)"
            raise ValueError(f"result does not match a case in this suite: {label}")
        # 生命周期执行的天然幂等键：每个用例一个结果。若客户端
        # 在提交后超时并重试，不要重复写入步骤、
        # 产物、日志或计数器。
        if case.id in seen_case_ids:
            continue
        if run.status is not RunStatus.RUNNING:
            # 已完结的执行不可变。对先前已追加用例的
            # 重试已在上文处理；真正的新用例需要一次新执行。
            raise ValueError(f"run {run.id} is already finalized")
        seen_case_ids.add(case.id)
        case_outcome = _OUTCOME.get(r.outcome, StepOutcome.ERROR)
        total_ms += r.duration_ms

        # 每个记录的步骤一条 run_step，使 Web 的步骤面板足够细
        # （「Step 1 … PASS，Step 2 … PASS」），而不是每个用例一行。
        first_run_step_id: str | None = None
        if r.steps:
            step_seq, first_run_step_id = await _append_recorded_steps(
                result=r,
                case=case,
                run=run,
                now=now,
                step_seq=step_seq,
                step_repo=step_repo,
                artifact_repo=artifact_repo,
            )
        else:
            step_seq += 1
            rs = await step_repo.create_step(
                run_id=run.id,
                case_id=case.id,
                step_order=step_seq,
                outcome=case_outcome,
                started_at=None,
                completed_at=now,
                duration_ms=r.duration_ms,
                stdout=r.stdout or None,
                stderr=r.stderr or None,
                error_message=r.error or None,
                state_snapshot={"failureKind": r.failure_kind} if r.failure_kind else None,
            )
            first_run_step_id = rs.id

        # 把捕获的输出持久化为该执行的日志流（喂给日志页签——
        # GET /runs/:id/logs 读 run_step_logs，此前只有 ARQ 编排器
        # 会写；摄取来的执行一直是「未记录日志」）。
        log_lines = _result_log_lines(r)
        if log_lines:
            log_seq += 1
            await log_repo.append(
                run_id=run.id,
                run_step_id=first_run_step_id,
                level="info",
                message=f"=== {case.public_id} {r.slug or r.name} ({r.outcome}) ===",
                seq=log_seq,
            )
            log_seq = await _append_result_logs(
                lines=log_lines,
                run_id=run.id,
                run_step_id=first_run_step_id,
                log_seq=log_seq,
                log_repo=log_repo,
            )

        # 把该用例的视频 / 截图挂到它的第一个执行步骤上。
        if first_run_step_id is not None:
            await _append_result_artifacts(
                artifacts=r.artifacts,
                run_step_id=first_run_step_id,
                artifact_repo=artifact_repo,
            )

        await case_repo.update(
            case.id,
            TestCaseUpdate(
                last_run_id=run.id,
                last_run_result=r.outcome,
                last_run_at=now,
                last_failure_reason=r.error or None,
                last_duration_ms=r.duration_ms,
            ),
        )
        if case_outcome is StepOutcome.PASS:
            passed += 1
        elif case_outcome in (StepOutcome.FAIL, StepOutcome.ERROR):
            failed += 1
        total += 1

    # Skips are not failed assertions, but an incomplete run still cannot pass.
    final = RunStatus.RUNNING
    if body.finalize:
        final = RunStatus.PASS if total > 0 and passed == total else RunStatus.FAIL
    await run_repo.update(
        run.id,
        RunUpdate(
            status=final,
            completed_at=now if body.finalize else None,
            duration_ms=total_ms,
            total_steps=total,
            passed_steps=passed,
            failed_steps=failed,
            metadata_json=(
                {
                    **(run.metadata_json or {}),
                    "coverage": body.coverage_summary,
                }
                if body.coverage_summary is not None
                else run.metadata_json
            ),
        ),
    )
    return RunIngestResult(
        run_id=run.id,
        project_id=project_id,
        status=final.value,
        total=total,
        passed=passed,
        failed=failed,
    )
