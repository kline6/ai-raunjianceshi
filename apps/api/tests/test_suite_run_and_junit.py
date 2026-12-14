"""suite-run + JUnit 报告端点的集成测试用例（#2）。

* ``POST /api/v1/suites/{suite_id}/run`` — 从套件的活动用例推导出选择，创建一个捆绑包运行，入队 ARQ 任务（录制占位符）。
* ``GET /api/v1/runs/{run_id}/report.junit`` — 将运行的持久化步骤渲染为 CI 可消费的 JUnit XML。

这与 ``test_runs_create.py`` 中的播种 / ARQ 占位符 / ASGI 生命周期模式相对应。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from xml.etree.ElementTree import fromstring

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from divine_api.deps.arq import get_arq
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run, RunStep
from divine_db.public_id import set_workspace_id
from divine_runner.jobs.run_test_case import run_test_case
from divine_runner.local_ctx import build_local_ctx
from divine_shared.domain.enums import (
    CaseSource,
    RunStatus,
    RunTrigger,
    StepOutcome,
    TargetKind,
)
from sqlalchemy import select

if TYPE_CHECKING:
    from api_harness import ApiDb


@dataclass
class _RecordingJob:
    job_id: str


@dataclass
class _RecordingArq:
    enqueued: list[tuple[str, tuple[object, ...], dict[str, object]]] = field(default_factory=list)

    async def enqueue_job(self, function: str, *args: object, **kwargs: object) -> _RecordingJob:
        self.enqueued.append((function, args, kwargs))
        return _RecordingJob(job_id=f"job-{len(self.enqueued)}")


def _override_arq(app: Any, arq: _RecordingArq) -> None:
    async def _get_recording_arq() -> _RecordingArq:
        return arq

    app.dependency_overrides[get_arq] = _get_recording_arq


async def _seed_suite_with_cases(
    api_db: ApiDb, ws_id: str, *, slug: str, n_cases: int
) -> tuple[Project, Suite, list[TestCase]]:
    """生成一个项目 + 测试集 + ``n_cases`` 个活动用例，每个用例包含一个捆绑步骤."""
    await api_db.seed_ready_llm(ws_id)
    project = Project(workspace_id=ws_id, slug=slug, name="P")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="Smoke Suite", order=0)
    await api_db.add_all([suite])
    cases: list[TestCase] = []
    for i in range(n_cases):
        case = TestCase(
            suite_id=suite.id,
            public_id=f"TC-{slug}-{i + 1}",
            name=f"case {i + 1}",
            source=CaseSource.MANUAL,
            order_in_suite=i,
        )
        await api_db.add_all([case])
        await api_db.add_all(
            [
                TestStep(
                    case_id=case.id,
                    order=1,
                    action="GET /ping",
                    expected="200",
                    mcp_provider="api-http-mcp",
                    target_kind=TargetKind.BE_REST,
                )
            ]
        )
        cases.append(case)
    return project, suite, cases


@pytest.mark.asyncio
async def test_suite_run_creates_bundle_and_enqueues(api_db: ApiDb) -> None:
    """202，name 默认为测试集名称，ARQ 仅排队一次并执行用例."""
    user = await api_db.seed_user(email="suite-run-ok@example.com")
    ws = await api_db.member_workspace(user, slug="suite-run-ok-ws")
    _project, suite, _cases = await _seed_suite_with_cases(
        api_db, ws.id, slug="suite-run-ok-p", n_cases=2
    )

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/suites/{suite.id}/run",
                json={"env": "staging"},
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["status"] == "QUEUED"
    assert body["name"] == "Smoke Suite"  # 从测试集名称中默认跳过
    assert body["publicId"].startswith("R-")
    assert len(arq.enqueued) == 1
    function, args, _kwargs = arq.enqueued[0]
    assert function == "run_test_case"
    assert args == (body["id"],)


@pytest.mark.asyncio
async def test_suite_run_empty_suite_returns_400(api_db: ApiDb) -> None:
    """一个没有活跃用例的测试集返回400，不会进入队列。"""
    user = await api_db.seed_user(email="suite-run-empty@example.com")
    ws = await api_db.member_workspace(user, slug="suite-run-empty-ws")
    project = Project(workspace_id=ws.id, slug="suite-run-empty-p", name="P")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="Empty", order=0)
    await api_db.add_all([suite])

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/suites/{suite.id}/run",
                json={},
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 400
    assert "no active cases" in resp.json()["detail"]
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_suite_run_cross_workspace_returns_400(api_db: ApiDb) -> None:
    """来自另一个工作区的测试集ID看起来像是'未找到'（400）。"""
    owner = await api_db.seed_user(email="suite-run-owner@example.com")
    ws_a = await api_db.member_workspace(owner, slug="suite-run-a-ws")
    _project, suite, _cases = await _seed_suite_with_cases(
        api_db, ws_a.id, slug="suite-run-a-p", n_cases=1
    )
    other = await api_db.seed_user(email="suite-run-other@example.com")
    ws_b = await api_db.member_workspace(other, slug="suite-run-b-ws")

    arq = _RecordingArq()
    app = api_db.app_for(other)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/suites/{suite.id}/run",
                json={},
                headers={"X-Workspace-Id": ws_b.id},
            )
    assert resp.status_code == 400
    assert "suite not found" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_run_junit_report_rolls_up_steps(api_db: ApiDb) -> None:
    """JUnit XML 反映了一次执行的步骤：1个用例，1个失败，application/xml。"""
    user = await api_db.seed_user(email="junit-ok@example.com")
    ws = await api_db.member_workspace(user, slug="junit-ok-ws")
    _project, _suite, cases = await _seed_suite_with_cases(
        api_db, ws.id, slug="junit-ok-p", n_cases=1
    )
    case = cases[0]

    run = Run(
        project_id=_project.id,
        name="ci-run",
        env="staging",
        trigger=RunTrigger.MANUAL,
        status=RunStatus.FAIL,
    )
    set_workspace_id(run, ws.id)
    await api_db.add_all([run])
    await api_db.add_all(
        [
            RunStep(
                run_id=run.id,
                case_id=case.id,
                step_order=1,
                outcome=StepOutcome.PASS,
                duration_ms=100,
            ),
            RunStep(
                run_id=run.id,
                case_id=case.id,
                step_order=2,
                outcome=StepOutcome.FAIL,
                duration_ms=50,
                error_message="expected 200 got 500",
            ),
        ]
    )

    app = api_db.app_for(user)
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.get(
                f"/api/v1/runs/{run.id}/report.junit",
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/xml")
    root = fromstring(resp.text)
    assert root.tag == "testsuites"
    assert root.attrib["tests"] == "1"
    assert root.attrib["failures"] == "1"
    assert root.attrib["errors"] == "0"
    assert root.attrib["time"] == "0.150"
    failure = root.find("./testsuite/testcase/failure")
    assert failure is not None
    assert failure.attrib["message"] == "expected 200 got 500"


@pytest.mark.asyncio
async def test_run_junit_report_cross_workspace_404(api_db: ApiDb) -> None:
    """来自另一个工作区的执行ID返回404。"""
    owner = await api_db.seed_user(email="junit-owner@example.com")
    ws_a = await api_db.member_workspace(owner, slug="junit-a-ws")
    project, _suite, _cases = await _seed_suite_with_cases(
        api_db, ws_a.id, slug="junit-a-p", n_cases=1
    )
    run = Run(
        project_id=project.id,
        name="ci-run",
        env="staging",
        trigger=RunTrigger.MANUAL,
        status=RunStatus.PASS,
    )
    set_workspace_id(run, ws_a.id)
    await api_db.add_all([run])

    other = await api_db.seed_user(email="junit-other@example.com")
    ws_b = await api_db.member_workspace(other, slug="junit-b-ws")
    app = api_db.app_for(other)
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.get(
                f"/api/v1/runs/{run.id}/report.junit",
                headers={"X-Workspace-Id": ws_b.id},
            )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_gate_requires_current_complete_suite_pass(
    api_db: ApiDb, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await api_db.seed_user(email="gate-check@example.com")
    ws = await api_db.member_workspace(user, slug="gate-check")
    project, suite, cases = await _seed_suite_with_cases(api_db, ws.id, slug="gate", n_cases=1)
    async with api_db.maker() as db:
        current = await db.get(Project, project.id)
        assert current
        current.gating_suite_id = suite.id
        await db.commit()

    async def set_expected(value: float) -> None:
        async with api_db.maker() as db:
            step = await db.scalar(select(TestStep).where(TestStep.case_id == cases[0].id))
            assert step is not None
            step.code = json.dumps(
                {
                    "tool": "http.assert_json_path",
                    "arguments": {
                        "result": {"body_json": {"autumn_pct": 75.06}},
                        "path": "$.autumn_pct",
                        "equals": value,
                    },
                }
            )
            await db.commit()

    monkeypatch.setenv(
        "DIVINE_RUNNER_DATABASE_URL",
        api_db.maker.kw["bind"].url.render_as_string(hide_password=False),
    )
    monkeypatch.setenv("DIVINE_RUNNER_ARTIFACTS_BACKEND", "local")
    monkeypatch.setenv("DIVINE_RUNNER_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    runner: dict[str, Any] = {}
    await build_local_ctx(runner)
    headers = {"X-Workspace-Id": ws.id}
    url = f"/api/v1/analytics/readiness?projectId={project.id}"
    app = api_db.app_for(user)
    _override_arq(app, _RecordingArq())
    try:
        async with LifespanManager(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:

                async def launch() -> str:
                    response = await c.post(
                        f"/api/v1/suites/{suite.id}/run",
                        json={"gatingProjectId": project.id},
                        headers=headers,
                    )
                    assert response.status_code == 202, response.text
                    return str(response.json()["id"])

                before = (await c.get(url, headers=headers)).json()
                assert (before["gate_status"], before["score"]) == ("NOT_RUN", 0)
                summary_only_id = await launch()
                async with api_db.maker() as db:
                    run = await db.get(Run, summary_only_id)
                    assert run
                    run.status = RunStatus.PASS
                    run.total_steps = run.passed_steps = 1
                    await db.commit()
                incomplete = (await c.get(url, headers=headers)).json()
                assert (incomplete["gate_status"], incomplete["score"]) == ("INCOMPLETE", 0)

                for value, status, score in ((75.06, "PASS", 100), (75.07, "FAIL", 0)):
                    await set_expected(value)
                    result = await run_test_case(runner, await launch())
                    assert result["status"] == status, result
                    state = (await c.get(url, headers=headers)).json()
                    assert (state["gate_status"], state["score"]) == (status, score)
    finally:
        await runner["pool"].shutdown()
        await runner["engine"].dispose()
