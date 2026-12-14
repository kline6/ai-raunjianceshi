"""POST /api/v1/projects/{project_id}/exports/uat — UAT PDF 导出端点测试。"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_api.services import uat_document_service
from divine_api.services.uat_document import UatDocument
from divine_api.services.uat_renderer import render_pdf
from divine_db.models.audit import AuditLog
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run, RunStep
from divine_shared.domain.enums import CaseSource, RunStatus, RunTrigger, StepOutcome
from sqlalchemy import select

if TYPE_CHECKING:
    from api_harness import ApiDb


async def _uat_audits(api_db: ApiDb) -> list[AuditLog]:
    """从全新会话检查导出事务是否已提交。"""
    async with api_db.maker() as session:
        return list(await session.scalars(select(AuditLog).where(AuditLog.action == "uat_export")))


async def _seed_case(
    api_db: ApiDb,
    ws_id: str,
    project_id: str,
    *,
    public_id: str = "TC-UAT1",
) -> tuple[Suite, TestCase]:
    suite = Suite(project_id=project_id, name="UAT Suite", order=0)
    await api_db.add_all([suite])
    case = TestCase(
        suite_id=suite.id,
        workspace_id=ws_id,
        public_id=public_id,
        name="Login smoke",
        source=CaseSource.MANUAL,
    )
    await api_db.add_all([case])
    # 用例提交后才有步骤需要的 case.id
    step = TestStep(
        case_id=case.id, order=0, action="Open login page", expected="Login form visible"
    )
    await api_db.add_all([step])
    return suite, case


@pytest.mark.asyncio
async def test_uat_export_200_returns_pdf(api_db: ApiDb) -> None:
    """导出一个未运行的用例应返回 200 和 PDF 字节。"""
    user = await api_db.seed_user(email="uat-export@example.com")
    ws = await api_db.member_workspace(user, slug="uat-export-ws")
    proj = Project(workspace_id=ws.id, slug="uat-proj", name="UAT Project")
    await api_db.add_all([proj])
    _, case = await _seed_case(api_db, ws.id, proj.id)

    async with api_db.client(user) as c:
        resp = await c.post(
            f"/api/v1/projects/{proj.id}/exports/uat",
            json={"case_ids": [case.id], "title": "UAT Smoke", "locale": "zh"},
            headers={"X-Workspace-Id": ws.id},
        )

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content[:5] == b"%PDF-"
    [audit] = await _uat_audits(api_db)
    assert audit.user_id == user.id
    assert audit.workspace_id == ws.id
    assert audit.resource_type == "project"
    assert audit.resource_id == proj.id
    assert audit.metadata_json == {"case_count": 1, "locale": "zh"}


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", [StepOutcome.PASS, StepOutcome.ERROR])
async def test_uat_export_200_with_run(
    api_db: ApiDb, monkeypatch: pytest.MonkeyPatch, outcome: StepOutcome
) -> None:
    """核对交给实际 PDF 渲染器的实测结果、状态和预期。"""
    rendered: list[UatDocument] = []

    def capture(doc: UatDocument) -> bytes:
        rendered.append(doc)
        return render_pdf(doc)

    monkeypatch.setattr(uat_document_service, "render_pdf", capture)
    user = await api_db.seed_user(email="uat-export-run@example.com")
    ws = await api_db.member_workspace(user, slug="uat-export-run-ws")
    proj = Project(workspace_id=ws.id, slug="uat-proj-run", name="UAT Run Project")
    await api_db.add_all([proj])
    _, case = await _seed_case(api_db, ws.id, proj.id, public_id="TC-UAT2")

    run = Run(
        public_id="RUN-UAT1",
        workspace_id=ws.id,
        project_id=proj.id,
        name="smoke",
        trigger=RunTrigger.MANUAL,
        status=RunStatus.PASS if outcome == StepOutcome.PASS else RunStatus.FAIL,
    )
    await api_db.add_all([run])
    await api_db.add_all(
        [
            RunStep(
                run_id=run.id,
                case_id=case.id,
                step_order=4,
                outcome=outcome,
                error_message="LLM_NOT_READY" if outcome == StepOutcome.ERROR else None,
            )
        ]
    )
    # 通过 last_run_id 关联最近执行
    async with api_db.maker() as session:
        from divine_db.models.case import TestCase as TC
        from sqlalchemy import update

        await session.execute(update(TC).where(TC.id == case.id).values(last_run_id=run.id))
        await session.commit()

    async with api_db.client(user) as c:
        resp = await c.post(
            f"/api/v1/projects/{proj.id}/exports/uat",
            json={"case_ids": [case.id], "title": "UAT Smoke Run", "locale": "en"},
            headers={"X-Workspace-Id": ws.id},
        )

    assert resp.status_code == 200
    assert resp.content[:5] == b"%PDF-"
    row = rendered[0].sections[0].rows[0]
    assert row.expected == ["Login form visible"]
    if outcome == StepOutcome.ERROR:
        assert row.results == ["Not executed · LLM_NOT_READY"]
        assert row.status == "FAILED" and rendered[0].pass_pct == 0
    else:
        assert row.results == ["Passed"]
        assert row.status == "PASSED" and rendered[0].pass_pct == 100


@pytest.mark.asyncio
async def test_uat_export_404_unknown_case(api_db: ApiDb) -> None:
    """数据库中不存在的 case_id → 404。"""
    user = await api_db.seed_user(email="uat-404@example.com")
    ws = await api_db.member_workspace(user, slug="uat-404-ws")
    proj = Project(workspace_id=ws.id, slug="uat-proj-404", name="P")
    await api_db.add_all([proj])

    async with api_db.client(user) as c:
        resp = await c.post(
            f"/api/v1/projects/{proj.id}/exports/uat",
            json={"case_ids": ["nonexistent-case-id"], "title": "UAT", "locale": "zh"},
            headers={"X-Workspace-Id": ws.id},
        )

    assert resp.status_code == 404
    assert await _uat_audits(api_db) == []


@pytest.mark.asyncio
async def test_uat_export_404_case_in_different_project(api_db: ApiDb) -> None:
    """一个有效的用例但属于不同的项目 → 404。"""
    user = await api_db.seed_user(email="uat-cross@example.com")
    ws = await api_db.member_workspace(user, slug="uat-cross-ws")

    # 项目 A 拥有该用例
    proj_a = Project(workspace_id=ws.id, slug="uat-proj-a", name="A")
    proj_b = Project(workspace_id=ws.id, slug="uat-proj-b", name="B")
    await api_db.add_all([proj_a, proj_b])
    _, case = await _seed_case(api_db, ws.id, proj_a.id, public_id="TC-UAT-X")

    # POST 到项目 B → 用例不属于项目 B → 404
    async with api_db.client(user) as c:
        resp = await c.post(
            f"/api/v1/projects/{proj_b.id}/exports/uat",
            json={"case_ids": [case.id], "title": "UAT", "locale": "zh"},
            headers={"X-Workspace-Id": ws.id},
        )

    assert resp.status_code == 404
    assert await _uat_audits(api_db) == []
