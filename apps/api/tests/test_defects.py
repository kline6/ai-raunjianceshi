"""任务7f — 缺陷读取端点测试（docs/API.md §3.6）。"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import pytest
from divine_agent.providers.mock import MockProvider
from divine_api.services import llm_credentials
from divine_api.services.defect_auto_filer import (
    DefectAutoFiler,
    DefectCategorizer,
    build_llm_diagnoser,
)
from divine_db.models.audit import AuditLog
from divine_db.models.case import TestCase
from divine_db.models.defect import Defect, ExternalIssue
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run, RunStep
from divine_shared.domain.enums import (
    CaseSource,
    DefectStatus,
    RunStatus,
    RunTrigger,
    Severity,
    StepOutcome,
)

if TYPE_CHECKING:
    from api_harness import ApiDb


def _defect(
    ws_id: str,
    public_id: str,
    *,
    severity: Severity = Severity.HIGH,
    status: DefectStatus = DefectStatus.OPEN,
    test_case_id: str | None = None,
) -> Defect:
    return Defect(
        public_id=public_id,
        workspace_id=ws_id,
        title="bug",
        severity=severity,
        status=status,
        created_by="seed",
        test_case_id=test_case_id,
    )


@pytest.mark.asyncio
async def test_list_defects_filter_status_open(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="def-status@example.com")
    ws = await api_db.member_workspace(user, slug="def-status-ws")
    await api_db.add_all(
        [
            _defect(ws.id, "SUIT-O1", status=DefectStatus.OPEN),
            _defect(ws.id, "SUIT-O2", status=DefectStatus.OPEN),
            _defect(ws.id, "SUIT-C1", status=DefectStatus.CLOSED),
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/defects?status=OPEN", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 2


@pytest.mark.asyncio
async def test_list_defects_filter_severity_critical(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="def-sev@example.com")
    ws = await api_db.member_workspace(user, slug="def-sev-ws")
    await api_db.add_all(
        [
            _defect(ws.id, "SUIT-CR1", severity=Severity.CRITICAL),
            _defect(ws.id, "SUIT-LO1", severity=Severity.LOW),
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/defects?severity=CRITICAL", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert {d["public_id"] for d in items} == {"SUIT-CR1"}


@pytest.mark.asyncio
async def test_get_defect_detail_includes_external_issues(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="def-ext@example.com")
    ws = await api_db.member_workspace(user, slug="def-ext-ws")
    proj = Project(workspace_id=ws.id, slug="def-proj", name="P")
    await api_db.add_all([proj])
    suite = Suite(project_id=proj.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(suite_id=suite.id, public_id="TC-DEF1", name="c", source=CaseSource.MANUAL)
    await api_db.add_all([case])
    defect = _defect(ws.id, "SUIT-EXT", test_case_id=case.id)
    await api_db.add_all([defect])
    await api_db.add_all(
        [
            ExternalIssue(
                defect_id=defect.id,
                provider="jira",
                external_id="PROJ-42",
                external_url="https://jira.example/PROJ-42",
            )
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get(f"/api/v1/defects/{defect.id}", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    data = resp.json()
    assert data["test_case_public_id"] == "TC-DEF1"
    assert len(data["external_issues"]) == 1
    assert data["external_issues"][0]["external_id"] == "PROJ-42"


@pytest.mark.asyncio
async def test_get_defect_timeline_includes_creation_and_audit_rows(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="def-tl@example.com")
    ws = await api_db.member_workspace(user, slug="def-tl-ws")
    defect = _defect(ws.id, "SUIT-TL")
    await api_db.add_all([defect])
    await api_db.add_all(
        [
            AuditLog(
                workspace_id=ws.id,
                action="defect.updated",
                resource_type="defects",
                resource_id=defect.id,
                user_id=user.id,
            )
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get(
            f"/api/v1/defects/{defect.id}/timeline", headers={"X-Workspace-Id": ws.id}
        )
    assert resp.status_code == 200
    entries = resp.json()
    actions = [e["action"] for e in entries]
    assert actions[0] == "created"
    assert "defect.updated" in actions


@pytest.mark.asyncio
async def test_get_defect_404_cross_workspace(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="def-x@example.com")
    ws = await api_db.member_workspace(user, slug="def-x-ws")
    other = await api_db.seed_workspace(slug="def-x-other", name="Other")
    defect = _defect(other.id, "SUIT-XX")
    await api_db.add_all([defect])

    async with api_db.client(user) as c:
        resp = await c.get(f"/api/v1/defects/{defect.id}", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "with_model", "kind"),
    [
        ("LLM_NOT_READY: workspace model not configured", False, "INFRA"),
        ("MCP_TOOL_FAILED: jsonpath $.status: 'ok' != 'broken'", True, "MANUAL_TRIAGE"),
    ],
)
async def test_auto_filed_failure_links_to_the_same_run_and_timeline(
    api_db: ApiDb, monkeypatch: pytest.MonkeyPatch, failure: str, with_model: bool, kind: str
) -> None:
    """同一条失败证据应贯穿自动登记、列表、两种 ID 的详情与时间线和原执行。"""
    user = await api_db.seed_user(email="defect-run@example.com")
    ws = await api_db.member_workspace(user, slug="defect-run")
    project = Project(workspace_id=ws.id, slug="defect-project", name="P")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(suite_id=suite.id, public_id="TC-1003", name="Status", source=CaseSource.MANUAL)
    run = Run(
        public_id="R-1000",
        project_id=project.id,
        name="Status check",
        trigger=RunTrigger.MANUAL,
        status=RunStatus.FAIL,
    )
    await api_db.add_all([case, run])
    step = RunStep(
        run_id=run.id,
        case_id=case.id,
        step_order=1,
        outcome=StepOutcome.FAIL,
        error_message=failure,
    )
    await api_db.add_all([step])
    if with_model:
        await api_db.seed_ready_llm(ws.id)
    # 复现只有断言差异、没有提交证据时模型仍声称发生回归的场景。
    provider = MockProvider(
        scripted=[
            '{"category":"REGRESSION","confidence":0.9,"root_cause":"A recent commit changed status",'
            '"suggested_fix":"Revert commit","evidence_quote":"jsonpath $.status"}'
        ]
    )
    resolve = AsyncMock(return_value=provider)
    monkeypatch.setattr(llm_credentials, "provider_for_config", resolve)
    filer = DefectAutoFiler(
        session_factory=api_db.maker,
        publisher=None,
        arq_pool=None,
        categorizer=DefectCategorizer(),
        diagnoser=build_llm_diagnoser(),
    )
    defect = await filer.file_for_failed_step(step.id)
    assert defect is not None and defect.public_id == "SUIT-1000"
    assert resolve.await_count == int(with_model)
    headers = {"X-Workspace-Id": ws.id}
    async with api_db.client(user, llm_ready=False) as client:
        listing = await client.get("/api/v1/defects?status=OPEN", headers=headers)
        assert listing.status_code == 200
        [item] = listing.json()["items"]
        assert item["failure_message"] == failure
        assert item["run_id"] == run.id
        assert item["agent_diagnosis_kind"] == kind
        assert item["diagnosis_confidence"] == (0 if with_model else None)
        assert "commit" not in (item["diagnosis_summary"] or "").lower()
        for ref in (defect.public_id, defect.id):
            detail = await client.get(f"/api/v1/defects/{ref}", headers=headers)
            assert detail.status_code == 200
            assert detail.json()["run_public_id"] == run.public_id
            assert detail.json()["test_case_public_id"] == case.public_id
            assert item.items() <= detail.json().items()
            timeline = await client.get(f"/api/v1/defects/{ref}/timeline", headers=headers)
            assert timeline.status_code == 200
            assert [event["action"] for event in timeline.json()] == [
                "created",
                "defect.auto_filed",
            ]
        url = f"/api/v1/runs/{item['run_id']}"
        linked_run = await client.get(url, headers=headers)
        assert linked_run.status_code == 200
        assert linked_run.json()["public_id"] == run.public_id
        steps = await client.get(f"{url}/steps", headers=headers)
        assert steps.status_code == 200
        assert steps.json()[0]["error_message"] == failure


@pytest.mark.asyncio
async def test_list_defects_scopes_optional_project(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="def-proj-filter@example.com")
    ws = await api_db.member_workspace(user, slug="def-proj-filter")
    other = await api_db.member_workspace(user, slug="def-proj-other")
    a = Project(workspace_id=ws.id, slug="a", name="A")
    b = Project(workspace_id=ws.id, slug="b", name="B")
    c = Project(workspace_id=other.id, slug="c", name="C")
    await api_db.add_all([a, b, c])
    suite = Suite(project_id=a.id, name="A suite", order=0)
    await api_db.add_all([suite])
    case = TestCase(suite_id=suite.id, public_id="TC-SCOPE", name="case", source=CaseSource.MANUAL)
    await api_db.add_all([case])
    await api_db.add_all([
        _defect(ws.id, "SUIT-PRJ", test_case_id=case.id),
        _defect(ws.id, "SUIT-UNASSIGNED"),
        _defect(other.id, "SUIT-OTHER"),
    ])
    headers = {"X-Workspace-Id": ws.id}
    async with api_db.client(user) as client:
        selected = await client.get("/api/v1/defects", params={"projectId": a.id}, headers=headers)
        empty = await client.get("/api/v1/defects", params={"projectId": b.id}, headers=headers)
        cross = await client.get("/api/v1/defects", params={"projectId": c.id}, headers=headers)
        whole = await client.get("/api/v1/defects", headers=headers)
        kpi_a = await client.get("/api/v1/analytics/kpis", params={"projectId": a.id}, headers=headers)
        kpi_b = await client.get("/api/v1/analytics/kpis", params={"projectId": b.id}, headers=headers)
    assert selected.status_code == empty.status_code == whole.status_code == 200
    assert {x["public_id"] for x in selected.json()["items"]} == {"SUIT-PRJ"}
    assert empty.json()["items"] == []
    assert cross.status_code == 404
    assert kpi_a.status_code == kpi_b.status_code == 200
    assert kpi_a.json()["defectsOpen"] == 1
    assert kpi_b.json()["defectsOpen"] == 0
    assert {x["public_id"] for x in whole.json()["items"]} == {"SUIT-PRJ", "SUIT-UNASSIGNED"}
