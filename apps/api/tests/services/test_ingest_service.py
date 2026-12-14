"""基于数据库的导入服务测试 — 复测加固。

涵盖：项目绑定验证/修复/永不重新创建，重新测试时的 TestCase 重用（无重复），STALE 标记 + 重新激活，每次重新测试时的 TestRun 创建，以及失败类型 persistence 保持。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from sqlalchemy import select
from divine_api.schemas.ingest import (
    BulkImportBody,
    IngestCase,
    IngestResult,
    IngestStep,
    ResolveProjectBody,
    RunIngestBody,
)
from divine_api.services.ingest_service import (
    ProjectNotFoundError,
    _sanitize_automation_code,
    _target,
    bulk_import_cases,
    ingest_run,
    resolve_project,
)
from divine_db.models.case import TestCase
from divine_db.models.run import Run, RunStep
from divine_shared.domain.enums import CaseStatus, RunStatus, TargetKind

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from api_harness import ApiDb


def test_target_routes_desktop_away_from_the_rest_default() -> None:
    """一个桌面测试集，用于部署到 BE_REST + HTTP 提供商，因为任何非“前端”的内容都会被转派到后端默认提供商 —— 所以它的步骤会被分派给一个无法驱动窗口的提供者。"""
    assert _target("frontend") == (TargetKind.FE_WEB, "playwright-mcp")
    assert _target("backend") == (TargetKind.BE_REST, "api-http-mcp")
    assert _target("desktop") == (TargetKind.FE_DESKTOP, "computer-use-mcp")


def test_ingest_sanitizes_legacy_inline_credentials() -> None:
    code = 'USERNAME = "person@example.com"\nPASSWORD = "top-secret"\n'
    sanitized = _sanitize_automation_code(code)
    assert sanitized is not None
    assert "person@example.com" not in sanitized and "top-secret" not in sanitized
    assert "DIVINE_TEST_USERNAME" in sanitized and "DIVINE_TEST_PASSWORD" in sanitized


def _case(slug: str) -> IngestCase:
    return IngestCase(
        source_ref=f"POST /api/{slug}",
        name=slug,
        slug=slug,
        title=slug.replace("_", " ").capitalize(),
        source="MCP",
        steps=[IngestStep(order=1, action="call", expected="201")],
    )


def _import_body(project_id: str = "") -> BulkImportBody:
    return BulkImportBody(
        project_id=project_id,
        project_slug="demo-app" if not project_id else "",
        project_name="Demo App" if not project_id else "",
        suite_name="Demo suite",
        mode="backend",
        cases=[_case("create_product"), _case("list_products")],
    )


@pytest.mark.asyncio
async def test_ingest_retest_matrix(api_db: ApiDb) -> None:
    ws = await api_db.seed_workspace(slug="ws-ingest", name="WS Ingest")

    async with api_db.maker() as session:
        # -- 首次设置：没有projectId → 通过slug查找或创建 ------------- #
        first = await bulk_import_cases(session, workspace_id=ws.id, body=_import_body())
        await session.commit()
        assert first.project_id
        assert [c.created for c in first.imported] == [True, True]
        project_id = first.project_id

        # -- 重新测试，没有变化：用例重用，零重复 ---------------- #
        again = await bulk_import_cases(
            session, workspace_id=ws.id, body=_import_body(project_id=project_id)
        )
        await session.commit()
        assert [c.created for c in again.imported] == [False, False]
        rows = (await session.scalars(select(TestCase))).all()
        assert len(rows) == 2

        # -- 无效的显式projectId：404语义，从不重新创建 -------- #
        with pytest.raises(ProjectNotFoundError):
            await bulk_import_cases(
                session, workspace_id=ws.id, body=_import_body(project_id="proj_nope")
            )
        await session.rollback()

        # -- 绑定解析：有效 / 修复 / 缺失 --------------------- #
        valid = await resolve_project(
            session, workspace_id=ws.id, body=ResolveProjectBody(projectId=project_id)
        )
        assert (valid.status, valid.matched_by) == ("valid", "id")
        repaired = await resolve_project(
            session,
            workspace_id=ws.id,
            body=ResolveProjectBody(
                project_id="proj_nope", project_slug="demo-app", project_name="Demo App"
            ),
        )
        assert (repaired.status, repaired.project_id) == ("repaired", project_id)
        missing = await resolve_project(
            session,
            workspace_id=ws.id,
            body=ResolveProjectBody(project_id="proj_nope", project_slug="other-app"),
        )
        assert missing.status == "missing" and not missing.candidates

        # -- 应用程序更改：一个场景消失 → 标记为过时 ---------------- #
        changed = BulkImportBody(
            project_id=project_id,
            suite_name="Demo suite",
            mode="backend",
            cases=[_case("create_product")],
            mark_stale=True,
        )
        stale_res = await bulk_import_cases(session, workspace_id=ws.id, body=changed)
        await session.commit()
        assert len(stale_res.stale) == 1
        stale_case = (
            await session.scalars(select(TestCase).where(TestCase.slug == "list_products"))
        ).one()
        assert stale_case.status is CaseStatus.STALE

        # -- 场景返回：过时状态翻转为激活 --------------------- #
        back = await bulk_import_cases(
            session, workspace_id=ws.id, body=_import_body(project_id=project_id)
        )
        await session.commit()
        assert [c.created for c in back.imported] == [False, False]  # 仍然没有重复
        reactivated = (
            await session.scalars(select(TestCase).where(TestCase.slug == "list_products"))
        ).one()
        assert reactivated.status is CaseStatus.ACTIVE

        # -- 每次重测 = 新的TestRun；failureKind 落在 run_steps 中 -------
        run_body = RunIngestBody(
            project_id=project_id,
            suite_name="Demo suite",
            name="retest run",
            results=[
                IngestResult(
                    slug="create_product",
                    outcome="FAILED",
                    duration_ms=42,
                    error="AssertionError: expected 201 ... got 400",
                    failure_kind="status_code_changed",
                )
            ],
        )
        run1 = await ingest_run(session, workspace_id=ws.id, body=run_body)
        await session.commit()
        run2 = await ingest_run(session, workspace_id=ws.id, body=run_body)
        await session.commit()
        assert run1.run_id != run2.run_id  # 重测从不重用现有的TestRun
        assert run1.project_id == project_id
        step = (await session.scalars(select(RunStep).where(RunStep.run_id == run1.run_id))).first()
        assert step is not None
        assert step.state_snapshot == {"failureKind": "status_code_changed"}
        case = (
            await session.scalars(select(TestCase).where(TestCase.slug == "create_product"))
        ).one()
        assert case.last_run_id == run2.run_id  # TestResult 指向最新的运行


@pytest.mark.asyncio
async def test_ingest_run_writes_log_stream(api_db: ApiDb) -> None:
    """生命周期中的 stdout/stderr 存储在 run_step_logs（日志标签来源）中。"""
    from divine_db.models.run_step_log import RunStepLog

    ws = await api_db.seed_workspace(slug="ws-logs", name="WS Logs")
    async with api_db.maker() as session:
        imported = await bulk_import_cases(session, workspace_id=ws.id, body=_import_body())
        await session.commit()
        body = RunIngestBody(
            project_id=imported.project_id,
            suite_name="Demo suite",
            name="log run",
            results=[
                IngestResult(
                    slug="create_product",
                    outcome="PASSED",
                    duration_ms=10,
                    stdout="GET /api/products 401\nassert ok",
                ),
                IngestResult(
                    slug="list_products",
                    outcome="FAILED",
                    duration_ms=20,
                    error="AssertionError: boom",
                    stderr="Traceback ...\nAssertionError: boom",
                ),
            ],
        )
        res = await ingest_run(session, workspace_id=ws.id, body=body)
        await session.commit()

        rows = (
            await session.scalars(
                select(RunStepLog)
                .where(RunStepLog.run_id == res.run_id)
                .order_by(RunStepLog.seq.asc())
            )
        ).all()
        messages = [r.message for r in rows]
        assert any("GET /api/products 401" in m for m in messages)
        assert any("AssertionError: boom" in m for m in messages)
        # 每个用例的头部行 + 单调序列 + 级别映射
        assert sum(m.startswith("===") for m in messages) == 2
        assert [r.seq for r in rows] == list(range(1, len(rows) + 1))
        assert {r.level for r in rows} == {"info", "error"}
        # 每行数据都关联于此运行的 run_step
        assert all(r.run_step_id for r in rows)


@pytest.mark.asyncio
async def test_ingest_run_appends_per_case_and_finalizes_idempotently(api_db: ApiDb) -> None:
    """增量发布者保持一个运行和重试从不重复用例。"""
    ws = await api_db.seed_workspace(slug="ws-stream", name="WS Stream")
    async with api_db.maker() as session:
        imported = await bulk_import_cases(session, workspace_id=ws.id, body=_import_body())
        await session.commit()

        started = await ingest_run(
            session,
            workspace_id=ws.id,
            body=RunIngestBody(
                project_id=imported.project_id,
                suite_name="Demo suite",
                name="streamed run",
                results=[],
                finalize=False,
            ),
        )
        await session.commit()
        assert started.status == "RUNNING" and started.total == 0

        first_body = RunIngestBody(
            run_id=started.run_id,
            project_id=imported.project_id,
            suite_name="Demo suite",
            name="streamed run",
            results=[IngestResult(slug="create_product", outcome="PASSED", duration_ms=10)],
            finalize=False,
        )
        first = await ingest_run(session, workspace_id=ws.id, body=first_body)
        await session.commit()
        retry = await ingest_run(session, workspace_id=ws.id, body=first_body)
        await session.commit()
        assert first.total == retry.total == 1

        second = await ingest_run(
            session,
            workspace_id=ws.id,
            body=RunIngestBody(
                run_id=started.run_id,
                project_id=imported.project_id,
                suite_name="Demo suite",
                name="streamed run",
                results=[IngestResult(slug="list_products", outcome="FAILED", duration_ms=20)],
                finalize=False,
            ),
        )
        await session.commit()
        assert (second.total, second.passed, second.failed) == (2, 1, 1)

        final = await ingest_run(
            session,
            workspace_id=ws.id,
            body=RunIngestBody(
                run_id=started.run_id,
                project_id=imported.project_id,
                suite_name="Demo suite",
                name="streamed run",
                results=[],
                finalize=True,
            ),
        )
        await session.commit()
        row = await session.get(Run, started.run_id)
        steps = (
            await session.scalars(select(RunStep).where(RunStep.run_id == started.run_id))
        ).all()
        assert final.status == "FAIL"
        assert row is not None and row.status is RunStatus.FAIL
        assert len(steps) == 2
