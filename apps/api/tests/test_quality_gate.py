"""发布门禁回归。使用独立 SQLite、真实 ASGI 路由和记录式队列。"""

from __future__ import annotations

import asyncio
import base64
import json
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from api_harness import ApiDb
from divine_api.deps.arq import get_arq
from divine_api.routers import runs
from divine_db.base import Base
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run, RunStep
from divine_mcp.pool import McpPool
from divine_runner.jobs.run_test_case import run_test_case
from divine_runner.local_ctx import build_local_ctx
from divine_shared.domain.enums import CaseSource, RunStatus, RunTrigger, StepOutcome, TargetKind
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine


def _assertion(expected: float) -> str:
    """内置 HTTP 断言直接读取本地响应样本。不发起网络请求。"""
    return json.dumps(
        {
            "tool": "http.assert_json_path",
            "arguments": {
                "result": {"body_json": {"autumn_pct": 75.06}},
                "path": "$.autumn_pct",
                "equals": expected,
            },
        }
    )


@dataclass
class Gate:
    db: ApiDb
    client: AsyncClient
    project: Project
    suite: Suite
    cases: list[TestCase]
    dispatch: AsyncMock

    async def readiness(self, status: str, score: int) -> None:
        response = await self.client.get(
            "/api/v1/analytics/readiness", params={"projectId": self.project.id}
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert (data["gate_status"], data["score"]) == (status, score)
        blockers = [b for b in data["blockers"] if b["type"] == "gating_suite"]
        assert len(blockers) == int(status not in ("PASS", "NOT_CONFIGURED"))

    async def launch(self) -> Response:
        return await self.client.post(
            f"/api/v1/suites/{self.suite.id}/run",
            json={"env": "staging", "gatingProjectId": self.project.id},
        )

    async def run_count(self) -> int:
        async with self.db.maker() as session:
            return (await session.scalar(select(func.count()).select_from(Run))) or 0


@pytest_asyncio.fixture
async def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Gate]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'gate.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        db = ApiDb(async_sessionmaker(engine, expire_on_commit=False))
        user = await db.seed_user(email="gate@example.com")
        ws = await db.member_workspace(user, slug="quality")
        project = Project(workspace_id=ws.id, name="Quality", slug="quality")
        await db.add_all([project])
        suite = Suite(project_id=project.id, name="Smoke")
        await db.add_all([suite])
        project.gating_suite_id = suite.id
        cases = [
            TestCase(
                suite_id=suite.id,
                public_id=f"TC-{i}",
                name=f"Case {i}",
                order_in_suite=i,
                source=CaseSource.MANUAL,
            )
            for i in range(2)
        ]
        await db.add_all([project, *cases])
        await db.add_all(
            [
                TestStep(
                    case_id=case.id,
                    order=1,
                    action="Check",
                    expected="OK",
                    code=_assertion(75.06),
                    mcp_provider="api-http-mcp",
                    target_kind=TargetKind.BE_REST,
                )
                for case in cases
            ]
        )
        dispatch = AsyncMock(return_value="job-gate")
        monkeypatch.setattr(runs, "dispatch_run", dispatch)
        app = db.app_for(user)
        app.dependency_overrides[get_arq] = lambda: None
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Workspace-Id": ws.id},
        ) as client:
            yield Gate(db, client, project, suite, cases, dispatch)
    finally:
        await engine.dispose()


Execute = Callable[[Response, str], Awaitable[str]]


@pytest_asyncio.fixture
async def execute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Execute]:
    """使用与 API 测试夹具相同的独立 SQLite。执行器和 MCP 均不打桩。"""
    monkeypatch.setenv("DIVINE_RUNNER_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'gate.db'}")
    monkeypatch.setenv("DIVINE_RUNNER_ARTIFACTS_BACKEND", "local")
    monkeypatch.setenv("DIVINE_RUNNER_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    ctx: dict[str, object] = {}
    await build_local_ctx(ctx)

    async def execute_run(response: Response, expected: str) -> str:
        assert response.status_code == 202, response.text
        run_id: str = response.json()["id"]
        result = await run_test_case(ctx, run_id)
        assert result["status"] == expected, result
        return run_id

    try:
        yield execute_run
    finally:
        await cast("McpPool", ctx["pool"]).shutdown()
        await cast("AsyncEngine", ctx["engine"]).dispose()


@pytest.mark.asyncio
async def test_missing_gate_is_not_a_pass_and_stale_button_cannot_execute(gate: Gate) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    gate.project.gating_suite_id = None
    await gate.db.add_all([gate.project])
    await gate.readiness("NOT_CONFIGURED", 100)
    stale = await gate.launch()
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "GATE_CHANGED"
    assert await gate.run_count() == 0
    gate.dispatch.assert_not_awaited()


@pytest.mark.asyncio
async def test_unverified_workspace_cannot_queue_gate(gate: Gate) -> None:
    await gate.readiness("NOT_RUN", 0)
    response = await gate.launch()
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "LLM_NOT_READY"
    assert await gate.run_count() == 0
    gate.dispatch.assert_not_awaited()


@pytest.mark.asyncio
async def test_gate_rejects_another_workspace_and_preserves_ordinary_suite_route(
    gate: Gate,
) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    foreign = await gate.db.seed_workspace(slug="other", name="Other")
    project = Project(workspace_id=foreign.id, name="Other", slug="other")
    await gate.db.add_all([project])
    suite = Suite(project_id=project.id, name="Other")
    await gate.db.add_all([suite])
    project.gating_suite_id = suite.id
    await gate.db.add_all([project])
    readiness = await gate.client.get(
        "/api/v1/analytics/readiness", params={"projectId": project.id}
    )
    assert readiness.status_code == 404
    stale = await gate.client.post(
        f"/api/v1/suites/{suite.id}/run", json={"gatingProjectId": project.id}
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "GATE_CHANGED"
    assert await gate.run_count() == 0
    gate.dispatch.assert_not_awaited()

    # 非门禁调用仍按原契约运行整套用例。
    gate.project.gating_suite_id = None
    await gate.db.add_all([gate.project])
    normal = await gate.client.post(f"/api/v1/suites/{gate.suite.id}/run", json={})
    assert normal.status_code == 202
    gate.dispatch.assert_awaited_once()


@pytest.mark.asyncio
async def test_case_without_steps_blocks_the_gate(gate: Gate) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    await gate.db.add_all(
        [TestCase(suite_id=gate.suite.id, public_id="TC-4", name="Empty", source=CaseSource.MANUAL)]
    )
    await gate.readiness("NO_STEPS", 0)
    rejected = await gate.launch()
    assert rejected.status_code == 400
    assert rejected.json()["detail"]["code"] == "GATE_NO_STEPS"
    assert await gate.run_count() == 0
    gate.dispatch.assert_not_awaited()


@pytest.mark.asyncio
async def test_single_case_run_is_not_a_suite_run(gate: Gate) -> None:
    gate.cases[1].deleted_at = datetime.now(UTC)
    await gate.db.add_all([gate.cases[1]])
    await gate.db.add_all(
        [
            Run(
                project_id=gate.project.id,
                public_id="R-991",
                name=gate.suite.name,
                trigger=RunTrigger.MANUAL,
                status=RunStatus.ERROR,
                metadata_json={"selection": [{"case_id": gate.cases[0].id}]},
            )
        ]
    )
    await gate.readiness("NOT_RUN", 0)


@pytest.mark.asyncio
async def test_empty_gate_cannot_launch(gate: Gate) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    for case in gate.cases:
        case.deleted_at = datetime.now(UTC)
    await gate.db.add_all(gate.cases)
    await gate.readiness("EMPTY", 0)
    assert (await gate.launch()).status_code == 400
    gate.dispatch.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_evidence_cannot_pass_even_if_counters_look_complete(gate: Gate) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    run_id = (await gate.launch()).json()["id"]
    async with gate.db.maker() as session:
        await session.execute(
            update(Run).where(Run.id == run_id).values(status="PASS", total_steps=2, passed_steps=2)
        )
        await session.commit()
    await gate.readiness("INCOMPLETE", 0)


@pytest.mark.asyncio
async def test_gate_exactly_once_and_requires_step_evidence(gate: Gate) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    first, second = await asyncio.gather(gate.launch(), gate.launch())
    assert sorted([first.status_code, second.status_code]) == [202, 409]
    accepted = first if first.status_code == 202 else second
    run_id = accepted.json()["id"]
    assert await gate.run_count() == 1
    gate.dispatch.assert_awaited_once()
    assert gate.dispatch.await_args.kwargs["run_id"] == run_id
    await gate.readiness("QUEUED", 0)

    async with gate.db.maker() as session:
        run = await session.get(Run, run_id)
        assert run is not None and run.metadata_json is not None
        assert run.metadata_json["suite_id"] == gate.suite.id
        assert run.metadata_json["selection"] == [{"case_id": c.id} for c in gate.cases]
        run.status = RunStatus.RUNNING
        await session.commit()
        await gate.readiness("RUNNING", 0)
        assert (await gate.launch()).status_code == 409
        gate.dispatch.assert_awaited_once()

        # 即使汇总字段全绿也不能放行缺少用例结果或跳过步骤的执行。
        run.status = RunStatus.PASS
        run.total_steps = run.passed_steps = 2
        session.add(
            RunStep(run_id=run.id, case_id=gate.cases[0].id, step_order=0, outcome=StepOutcome.PASS)
        )
        await session.commit()
        await gate.readiness("INCOMPLETE", 0)
        step = RunStep(
            run_id=run.id, case_id=gate.cases[1].id, step_order=1, outcome=StepOutcome.SKIP
        )
        session.add(step)
        await session.commit()
        await gate.readiness("INCOMPLETE", 0)
        step.outcome = StepOutcome.PASS
        await session.commit()
        # 旧版运行即使计数和明细全绿也不能证明当前版本。
        await gate.readiness("NOT_RUN", 0)

        # 最新一次执行优先。不能拿较早的 PASS 当凭证。
        next_run = await gate.launch()
        assert next_run.status_code == 202
        await gate.readiness("QUEUED", 0)
        for status in (RunStatus.FAIL, RunStatus.ERROR, RunStatus.CANCELLED, RunStatus.INTERRUPTED):
            await session.execute(
                update(Run).where(Run.id == next_run.json()["id"]).values(status=status)
            )
            await session.commit()
            await gate.readiness(status.value, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["add", "remove"])
async def test_member_change_invalidates_pass(gate: Gate, execute: Execute, change: str) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    await execute(await gate.launch(), "PASS")
    await gate.readiness("PASS", 100)
    if change == "add":
        extra = TestCase(
            suite_id=gate.suite.id, public_id="TC-3", name="New", source=CaseSource.MANUAL
        )
        await gate.db.add_all([extra])
        await gate.db.add_all([TestStep(case_id=extra.id, order=1, action="Check", expected="OK")])
    else:
        gate.cases[0].deleted_at = datetime.now(UTC)
        await gate.db.add_all([gate.cases[0]])
    await gate.readiness("NOT_RUN", 0)
    gate.suite.deleted_at = datetime.now(UTC)
    await gate.db.add_all([gate.suite])
    await gate.readiness("UNAVAILABLE", 0)


@pytest.mark.asyncio
async def test_gate_tracks_executed_assertions_and_full_reruns(
    gate: Gate, execute: Execute
) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    original = await execute(await gate.launch(), "PASS")
    await gate.readiness("PASS", 100)
    case_id = gate.cases[1].id
    case_url = f"/api/v1/test-cases/{case_id}"

    async def edit(expected: float) -> None:
        # 同一用例替换为同样数量的步骤。数据库步骤 id、位置基数和 JSON 排版会变化。
        step = {
            "action": "Check",
            "expected": "OK",
            "targetKind": "BE_REST",
            "mcpProvider": "api-http-mcp",
            "code": json.dumps(json.loads(_assertion(expected)), sort_keys=True, indent=2),
        }
        saved = await gate.client.patch(f"{case_url}/steps", json={"steps": [step]})
        assert saved.status_code == 200, saved.text
        assert saved.json()["steps"][0]["code"] == step["code"]

    renamed = await gate.client.patch(case_url, json={"name": "Renamed"})
    assert renamed.status_code == 200, renamed.text
    await edit(75.06)
    await gate.readiness("PASS", 100)
    await edit(75.07)
    await gate.readiness("NOT_RUN", 0)
    history = await gate.client.get(f"/api/v1/runs/{original}")
    assert history.json()["status"] == "PASS"

    rerun_url = f"/api/v1/runs/{original}/rerun"
    await execute(await gate.client.post(rerun_url, json={"caseIds": [case_id]}), "FAIL")
    await gate.readiness("NOT_RUN", 0)
    failed = await execute(await gate.client.post(rerun_url, json={}), "FAIL")
    await gate.readiness("FAIL", 0)
    failed_url = f"/api/v1/runs/{failed}/rerun"
    partial = await execute(await gate.client.post(failed_url, json={"failedOnly": True}), "FAIL")
    async with gate.db.maker() as session:
        row = await session.get(Run, partial)
        assert row is not None and "suite_id" not in row.metadata_json
    await gate.readiness("FAIL", 0)
    # 整套重跑入队后才修正断言。应以实际执行的版本为准。
    queued = await gate.client.post(failed_url, json={})
    await edit(75.06)
    await execute(queued, "PASS")
    await gate.readiness("PASS", 100)
    history = await gate.client.get(f"/api/v1/runs/{failed}")
    assert history.json()["status"] == "FAIL"


@pytest.mark.asyncio
async def test_gate_follows_selected_dataset_values(gate: Gate, execute: Execute) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    path = f"/api/v1/test-cases/{gate.cases[0].id}"
    code = json.loads(_assertion(75.06))
    code["arguments"]["equals"] = "{{share}}"
    code["arguments"]["result"]["body_json"]["autumn_pct"] = "75.06"
    step = {
        "action": "Check",
        "expected": "OK",
        "targetKind": "BE_REST",
        "mcpProvider": "api-http-mcp",
        "code": json.dumps(code),
    }
    assert (await gate.client.patch(f"{path}/steps", json={"steps": [step]})).status_code == 200

    async def dataset(active: str, other: str) -> None:
        rows = [
            {"values": {"share": other}},
            {"isDefault": True, "values": {"share": active}},
        ]
        saved = await gate.client.patch(path, json={"datasetRows": rows})
        assert saved.status_code == 200, saved.text

    await dataset("75.06", "75.08")
    await execute(await gate.launch(), "PASS")
    await dataset("75.06", "75.09")
    await gate.readiness("PASS", 100)
    await dataset("75.07", "75.09")
    await gate.readiness("NOT_RUN", 0)
    await execute(await gate.launch(), "FAIL")
    await gate.readiness("FAIL", 0)


async def _variable_step(gate: Gate, token: str) -> str:
    """用本地百分比样本作确定性断言。只有外部预期来自变量。"""
    path = f"/api/v1/test-cases/{gate.cases[1].id}"
    code = json.loads(_assertion(75.06))
    code["arguments"]["equals"] = token
    code["arguments"]["result"]["body_json"]["autumn_pct"] = "75.06"
    saved = await gate.client.patch(
        path + "/steps",
        json={
            "steps": [
                {
                    "action": "Check share",
                    "expected": "NBS 2025",
                    "targetKind": "BE_REST",
                    "mcpProvider": "api-http-mcp",
                    "code": json.dumps(code),
                }
            ]
        },
    )
    saved.raise_for_status()
    return path


@pytest.mark.asyncio
async def test_gate_tracks_effective_variable_revisions(gate: Gate, execute: Execute) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    path = await _variable_step(gate, "{{grain_share}}")
    workspace = f"/api/v1/workspaces/{gate.project.workspace_id}/variables"
    suite = f"/api/v1/suites/{gate.suite.id}/variables"

    async def add(scope: str, key: str, value: str) -> str:
        saved = await gate.client.post(scope, json={"key": key, "value": value})
        saved.raise_for_status()
        return f"{scope}/{saved.json()['id']}"

    async def change(url: str, value: str) -> None:
        saved = await gate.client.patch(url, json={"value": value})
        saved.raise_for_status()
        assert saved.json()["value"] == value

    ws_var = await add(workspace, "grain_share", "75.06")
    original = await execute(await gate.launch(), "PASS")
    await gate.readiness("PASS", 100)
    await add(suite, "unrelated", "75.07")
    await change(ws_var, "75.06")
    await gate.readiness("PASS", 100)

    await change(ws_var, "75.07")
    await gate.readiness("NOT_RUN", 0)
    await execute(await gate.launch(), "FAIL")
    await gate.readiness("FAIL", 0)
    override = await add(suite, "grain_share", "75.06")
    await gate.readiness("NOT_RUN", 0)
    await execute(await gate.launch(), "PASS")
    await change(ws_var, "75.08")
    await gate.readiness("PASS", 100)
    await change(override, "75.07")
    await gate.readiness("NOT_RUN", 0)
    await execute(await gate.launch(), "FAIL")
    await gate.readiness("FAIL", 0)

    # 队列中的定义尚未执行。按消费时生效的输入取证。
    queued = await gate.launch()
    await change(override, "75.06")
    await execute(queued, "PASS")
    await gate.readiness("PASS", 100)
    (await gate.client.delete(override)).raise_for_status()
    await gate.readiness("NOT_RUN", 0)
    rows = [{"values": {"grain_share": "75.06"}}]
    (await gate.client.patch(path, json={"datasetRows": rows})).raise_for_status()
    await execute(await gate.launch(), "PASS")
    await change(ws_var, "75.07")
    await add(suite, "grain_share", "75.07")
    await gate.readiness("PASS", 100)
    assert (await gate.client.get(f"/api/v1/runs/{original}")).json()["status"] == "PASS"


@pytest.mark.asyncio
async def test_gate_does_not_certify_unverifiable_runner_environment(
    gate: Gate, execute: Execute, monkeypatch: pytest.MonkeyPatch
) -> None:
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    await _variable_step(gate, "${GRAIN_SHARE_LOCAL_QA}")
    monkeypatch.setenv("GRAIN_SHARE_LOCAL_QA", "75.06")
    original = await execute(await gate.launch(), "PASS")
    # API 进程不能把自身环境当作下次 runner 将使用的环境。
    monkeypatch.setenv("GRAIN_SHARE_LOCAL_QA", "75.07")
    await gate.readiness("NOT_RUN", 0)
    await execute(await gate.launch(), "FAIL")
    await gate.readiness("NOT_RUN", 0)
    assert (await gate.client.get(f"/api/v1/runs/{original}")).json()["status"] == "PASS"


@pytest.mark.asyncio
async def test_gate_compares_encrypted_binding_without_decrypting_at_readiness(
    gate: Gate, execute: Execute, monkeypatch: pytest.MonkeyPatch
) -> None:
    """仅用公开统计值验证加密字段。读取就绪度时不应依赖解密。"""
    await gate.db.seed_ready_llm(gate.project.workspace_id)
    await _variable_step(gate, "{{grain_share}}")
    monkeypatch.setenv("DIVINE_ENCRYPTION_KEY", base64.urlsafe_b64encode(os.urandom(32)).decode())
    scope = f"/api/v1/suites/{gate.suite.id}/variables"
    saved = await gate.client.post(
        scope, json={"key": "grain_share", "value": "75.06", "isSecret": True}
    )
    saved.raise_for_status()
    url = f"{scope}/{saved.json()['id']}"
    original = await execute(await gate.launch(), "PASS")
    await gate.readiness("PASS", 100)
    async with gate.db.maker() as session:
        row = await session.get(Run, original)
        assert row is not None and row.metadata_json
        assert "75.06" not in json.dumps(row.metadata_json["gate_case_digests_v1"])
    (await gate.client.patch(url, json={"value": "75.06"})).raise_for_status()
    with monkeypatch.context() as no_key:
        no_key.delenv("DIVINE_ENCRYPTION_KEY")
        await gate.readiness("PASS", 100)
    (await gate.client.patch(url, json={"value": "75.07"})).raise_for_status()
    monkeypatch.delenv("DIVINE_ENCRYPTION_KEY")
    await gate.readiness("NOT_RUN", 0)
