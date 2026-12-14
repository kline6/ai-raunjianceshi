"""PRD → SSE → persisted DRAFT → fresh API readback. No network or model access."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from api_harness import ApiDb
from divine_agent.providers.base import CompletionResult, ModelCall
from divine_agent.providers.mock import MockProvider
from divine_api.services import generator_service
from divine_db.bootstrap import create_local_schema
from divine_db.models.agent import AgentSession
from divine_db.models.audit import AuditLog
from divine_db.models.case import TestCase as Case
from divine_db.models.generator_run import GeneratorRun
from divine_db.models.project import Project, Suite
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

PRD = "1. 点击结算 → 合计 90 元\n2. 点击取消 → 余额 120 元"
PAY = ("点击结算", "合计 90 元")
CANCEL = ("点击取消", "余额 120 元")


@pytest_asyncio.fixture
async def local_db(tmp_path: Path) -> AsyncIterator[ApiDb]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'prd.db').as_posix()}")
    try:
        await create_local_schema(engine)
        yield ApiDb(async_sessionmaker(engine, expire_on_commit=False))
    finally:
        await engine.dispose()


def output(*pairs: tuple[str, str]) -> CompletionResult:
    return CompletionResult(
        content=json.dumps(
            {
                "cases": [
                    {"title": action, "steps": [{"action": action, "expected": expected}]}
                    for action, expected in pairs
                ]
            }
        ),
        model="mock-1",
        tokens_in=12,
        tokens_out=7,
        cost_usd=0.003,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome", ["original", "recovered", "incomplete", "unavailable", "zero", "unassessed"]
)
async def test_prd_actual_endpoint(
    local_db: ApiDb,
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    user = await local_db.seed_user(email="generation@example.com")
    workspace = await local_db.member_workspace(user, slug="generation")
    project = Project(workspace_id=workspace.id, slug="acceptance", name="Acceptance")
    await local_db.add_all([project])
    suite = Suite(project_id=project.id, name="Regression", order=0)
    await local_db.add_all([suite])
    partial = outcome in {"incomplete", "unavailable", "zero"}
    script = {
        "original": [output(PAY, CANCEL)],
        "recovered": [output(PAY), output(CANCEL, ("点击结算", "合计 99 元"))],
        "incomplete": [output(PAY), output(("点击取消", "余额 900 元"))],
        "unavailable": [output(PAY)],
        "zero": [output(), output()],
        "unassessed": [output(PAY)],
    }[outcome]
    calls: list[ModelCall] = []

    class Capture(MockProvider):
        async def complete(self, call: ModelCall) -> CompletionResult:
            calls.append(call)
            return await super().complete(call)

    provider = Capture(scripted=list(script))
    monkeypatch.setattr(generator_service, "provider_for_credential", lambda _: provider)
    headers = {"X-Workspace-Id": workspace.id}
    text = "购物车结算" if outcome == "unassessed" else PRD
    async with local_db.client(user) as client:
        response = await client.post(
            "/api/v1/generators/prd",
            headers=headers,
            json={"target_suite_id": suite.id, "prd_text": text, "seed": 42},
        )
    events = [
        (frame.splitlines()[0][7:], json.loads(frame.splitlines()[1][6:]))
        for frame in response.text.strip().split("\n\n")
    ]
    assert response.status_code == 200
    expected = [PAY, CANCEL] if outcome in {"original", "recovered"} else [PAY]
    if outcome == "zero":
        expected = []
    assert [name for name, _ in events] == ["progress"] + ["case"] * len(expected) + [
        "error" if partial else "complete"
    ]
    final = events[-1][1]
    assert len(calls) == (1 if outcome in {"original", "unassessed"} else 2)
    assert final["coverage"]["attempts"] == len(calls)
    assert final["coverage"]["review_required"] is True
    assert final["cases_created"] == len(expected)
    assert final["public_ids"] == [data["public_id"] for name, data in events if name == "case"]
    assert final["tokens_in"] == 12 * len(script)
    assert final["tokens_out"] == 7 * len(script)
    if partial:
        assert final["code"] == "PRD_COVERAGE_INCOMPLETE"
        assert final["coverage"]["status"] == "incomplete"
        assert final["coverage"]["missing"] == (
            ["item_1", "item_2"] if not expected else ["item_2"]
        )
        if outcome == "unavailable":
            assert final["reason"] == "PROVIDER_UNAVAILABLE"
            assert "MOCK_SCRIPT_EXHAUSTED" not in response.text
    else:
        assert final["coverage"]["status"] == (
            "not_assessed" if outcome == "unassessed" else "matched"
        )
    async with local_db.maker() as session:
        agent = await session.get(AgentSession, final["agent_session_id"])
        run = await session.get(GeneratorRun, final["generator_run_id"])
        audit = await session.scalar(select(AuditLog).where(AuditLog.resource_id == run.id))
        assert run and agent and audit
        assert agent.status == ("incomplete" if partial else "completed")
        assert audit.action == "generator.prd." + agent.status
        assert run.output_case_ids_json == final["public_ids"]
        assert (
            agent.metadata_json["coverage"] == run.input_meta_json["coverage"] == final["coverage"]
        )
        assert agent.tokens_in == final["tokens_in"] and agent.tokens_out == final["tokens_out"]
        assert agent.cost_usd == Decimal("0.003") * len(script)
        rows = list(await session.scalars(select(Case).where(Case.suite_id == suite.id)))
        assert len(rows) == len(expected)
        assert all(row.generated_from["review_required"] is True for row in rows)
        assert all(
            row.generated_from["coverage_status"] == final["coverage"]["status"] for row in rows
        )
    persisted = []
    async with local_db.client(user) as client:
        for row in rows:
            detail = await client.get(f"/api/v1/test-cases/{row.id}", headers=headers)
            assert detail.status_code == 200, detail.text
            data = detail.json()
            assert data["status"] == "DRAFT" and data["source"] == "AI"
            assert data["public_id"] in final["public_ids"]
            persisted.extend((step["action"], step["expected"]) for step in data["steps"])
    assert sorted(persisted) == sorted(expected)
