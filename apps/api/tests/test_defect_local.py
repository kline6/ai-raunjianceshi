"""SQLite 缺陷时间线与失败重放。无需 Postgres 或外部服务。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from divine_api.services.defect_auto_filer import DefectAutoFiler, DefectCategorizer
from divine_db.bootstrap import create_local_schema
from divine_db.models.audit import AuditLog
from divine_db.models.case import TestCase as Case
from divine_db.models.defect import Defect
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run, RunStep
from divine_db.models.workspace import Workspace
from divine_db.public_id import set_workspace_id
from divine_db.repositories.defects import DefectRepo
from divine_shared.domain.enums import (
    CaseSource,
    DefectStatus,
    RunTrigger,
    Severity,
    StepOutcome,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def local_db() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        await create_local_schema(engine)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def test_local_timeline_normalizes_reloaded_audit_times(
    local_db: async_sessionmaker[AsyncSession],
) -> None:
    async with local_db() as session:
        ws = Workspace(slug="timeline", name="Timeline")
        session.add(ws)
        await session.flush()
        defect = Defect(
            workspace_id=ws.id,
            title="Manual finding",
            severity=Severity.HIGH,
            created_by="user:qa",
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        set_workspace_id(defect, ws.id)
        session.add(defect)
        await session.flush()
        for day, action in ((3, "resolved"), (2, "updated")):
            session.add(
                AuditLog(
                    workspace_id=ws.id,
                    resource_id=defect.id,
                    resource_type="defect",
                    action=action,
                    created_at=datetime(2025, 1, day, tzinfo=UTC),
                )
            )
        await session.commit()

    # 另开会话从 SQLite 读回时间戳以免复用内存对象。
    async with local_db() as session:
        entries = await DefectRepo(session).timeline(defect.id)
    assert [e.action for e in entries] == ["created", "updated", "resolved"]
    assert [e.at for e in entries] == [datetime(2025, 1, day, tzinfo=UTC) for day in (1, 2, 3)]


async def test_local_auto_filing_replay_keeps_manual_and_other_runs(
    local_db: async_sessionmaker[AsyncSession],
) -> None:
    async with local_db() as session:
        ws = Workspace(slug="replay", name="Replay")
        session.add(ws)
        await session.flush()
        project = Project(workspace_id=ws.id, slug="project", name="Project")
        session.add(project)
        await session.flush()
        suite = Suite(project_id=project.id, name="Suite")
        session.add(suite)
        await session.flush()
        case = Case(suite_id=suite.id, name="Check total", source=CaseSource.MANUAL)
        set_workspace_id(case, ws.id)
        session.add(case)
        await session.flush()
        steps: list[RunStep] = []
        for name in ("original", "rerun"):
            run = Run(project_id=project.id, name=name, trigger=RunTrigger.MANUAL)
            set_workspace_id(run, ws.id)
            session.add(run)
            await session.flush()
            step = RunStep(run_id=run.id, case_id=case.id, step_order=0, outcome=StepOutcome.FAIL)
            steps.append(step)
            session.add(step)
        manual = Defect(
            workspace_id=ws.id,
            test_case_id=case.id,
            run_id=steps[0].run_id,
            title="Keep this record",
            severity=Severity.HIGH,
            created_by="user:qa",
        )
        set_workspace_id(manual, ws.id)
        session.add(manual)
        await session.commit()

    filer = DefectAutoFiler(local_db, None, None, DefectCategorizer())
    first = await filer.file_for_failed_step(steps[0].id)
    assert first is not None
    assert await filer.file_for_failed_step(steps[0].id) is None
    async with local_db() as session:
        existing = await session.get(Defect, first.id)
        assert existing is not None
        existing.status = DefectStatus.CLOSED
        await session.commit()

    assert await filer.file_for_failed_step(steps[0].id) is None
    second = await filer.file_for_failed_step(steps[1].id)
    assert second is not None and second.run_id == steps[1].run_id
    async with local_db() as session:
        rows = (await session.scalars(select(Defect))).all()
        assert {d.id: d.status for d in rows} == {
            manual.id: DefectStatus.OPEN,
            first.id: DefectStatus.CLOSED,
            second.id: DefectStatus.OPEN,
        }
        audits = await session.scalars(
            select(AuditLog.resource_id).where(AuditLog.action == "defect.auto_filed")
        )
        assert sorted(audits.all()) == sorted([first.id, second.id])
