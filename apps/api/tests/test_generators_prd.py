"""针对 ``POST /api/v1/generators/prd`` 的测试（M3-6，LLM驱动）。

在真实数据库中测试端点合同，使用确定性的 ``mock`` 提供商作为工作区的活动LLM：就绪门禁（未配置LLM时返回409），套件范围（404），SSE生命周期（``progress`` → ``complete``），以及可重复性副作用——持久化的生成器运行（来源=prd）和代理会话（类型=GENERATION，提供商=mock）。

分别验证模型响应有效、格式错误和无可用步骤时的 SSE 终态。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from divine_agent.providers.base import CompletionResult
from divine_agent.providers.mock import MockProvider
from divine_api.services import generator_service
from sqlalchemy import select
from divine_db.models.agent import AgentSession
from divine_db.models.generator_run import GeneratorRun
from divine_db.models.llm_config import LLMConfig
from divine_db.models.project import Project, Suite
from divine_shared.domain.enums import AgentSessionKind

if TYPE_CHECKING:
    import httpx
    from api_harness import ApiDb


async def _project_suite(api_db: ApiDb, ws_id: str, *, slug: str = "prd-proj") -> Suite:
    project = Project(workspace_id=ws_id, slug=slug, name="P")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="S", order=0)
    await api_db.add_all([suite])
    return suite


async def _activate_mock_llm(api_db: ApiDb, ws_id: str) -> None:
    """将 ``mock`` 设置为活动验证的工作区LLM。"""
    await api_db.add_all(
        [
            LLMConfig(
                workspace_id=ws_id,
                provider="mock",
                model="mock-1",
                api_key_encrypted=None,
                config_json={},
                is_active=True,
            )
        ]
    )


def _parse_sse(body: str) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []
    for raw_block in body.split("\n\n"):
        block = raw_block.strip("\n")
        if not block:
            continue
        lines = block.split("\n")
        assert lines[0].startswith("event: "), f"bad event line: {lines[0]!r}"
        assert lines[1].startswith("data: "), f"bad data line: {lines[1]!r}"
        events.append((lines[0][len("event: ") :], json.loads(lines[1][len("data: ") :])))
    return events


async def _post(
    client: httpx.AsyncClient, ws_id: str, payload: dict[str, object]
) -> httpx.Response:
    return await client.post(
        "/api/v1/generators/prd", headers={"X-Workspace-Id": ws_id}, json=payload
    )


@pytest.mark.asyncio
async def test_prd_requires_active_llm(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="prd-nollm@example.com")
    ws = await api_db.member_workspace(user, slug="prd-nollm-ws")
    suite = await _project_suite(api_db, ws.id)
    async with api_db.client(user, llm_ready=False) as c:
        resp = await _post(c, ws.id, {"target_suite_id": suite.id, "prd_text": "Users log in"})
    assert resp.status_code == 409, resp.text


@pytest.mark.asyncio
async def test_prd_unknown_suite_404(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="prd-404@example.com")
    ws = await api_db.member_workspace(user, slug="prd-404-ws")
    await _activate_mock_llm(api_db, ws.id)
    async with api_db.client(user) as c:
        resp = await _post(c, ws.id, {"target_suite_id": "nope", "prd_text": "x"})
    assert resp.status_code == 404, resp.text


@pytest.mark.asyncio
async def test_prd_streams_and_persists_session(api_db: ApiDb, monkeypatch: pytest.MonkeyPatch) -> None:
    content = json.dumps({"cases": [{"title": "Checkout", "steps": [{"action": "Pay"}]}]})
    provider = MockProvider(scripted=[CompletionResult(content=content, model="mock")])
    monkeypatch.setattr(generator_service, "provider_for_credential", lambda _: provider)
    user = await api_db.seed_user(email="prd-ok@example.com")
    ws = await api_db.member_workspace(user, slug="prd-ok-ws")
    suite = await _project_suite(api_db, ws.id)
    await _activate_mock_llm(api_db, ws.id)

    async with api_db.client(user) as c:
        resp = await c.post(
            "/api/v1/generators/prd",
            headers={"X-Workspace-Id": ws.id},
            json={"target_suite_id": suite.id, "prd_text": "Users can checkout", "seed": 7},
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/event-stream")
        events = _parse_sse(resp.text)

    kinds = [k for k, _ in events]
    assert kinds == ["progress", "case", "complete"]
    assert events[-1][1]["cases_created"] == 1
    complete = events[-1][1]
    assert "agent_session_id" in complete
    assert "generator_run_id" in complete

    # 记录了一个 GeneratorRun (source=prd) 和一个 AgentSession (GENERATION/mock) 的持久化。
    async with api_db.maker() as session:
        run = await session.scalar(
            select(GeneratorRun).where(
                GeneratorRun.workspace_id == ws.id, GeneratorRun.source == "prd"
            )
        )
        sess = await session.scalar(select(AgentSession).where(AgentSession.workspace_id == ws.id))
    assert run is not None
    assert sess is not None
    assert sess.kind is AgentSessionKind.GENERATION
    assert sess.provider == "mock"
    assert sess.seed == 7
    assert sess.prompt_version_id is not None
    assert sess.status == "completed"


@pytest.mark.asyncio
async def test_prd_unauthenticated_401(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="prd-auth@example.com")
    ws = await api_db.member_workspace(user, slug="prd-auth-ws")
    suite = await _project_suite(api_db, ws.id)
    async with api_db.client(None) as c:  # 未登录用户 → 未认证
        resp = await _post(c, ws.id, {"target_suite_id": suite.id, "prd_text": "x"})
    assert resp.status_code == 401, resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("content", "reason", "field"), [
    ("生成失败，请稍后重试", "INVALID_MODEL_RESPONSE", ""),
    ('{"cases":"错误"}', "INVALID_CASE_FIELD", "cases"),
    ('{"cases":[{"title":"无步骤","steps":[]}]}', "NO_USABLE_CASES", ""),
    ('{"cases":[{"title":123,"steps":[{"action":"提交"}]}]}', "INVALID_CASE_FIELD", "cases[0].title"),
    ('{"cases":[{"title":"提交","steps":[{"action":{"id":4}}]}]}', "INVALID_CASE_FIELD", "cases[0].steps[0].action"),
])
async def test_invalid_prd_output_errors_without_saving(
    api_db: ApiDb, monkeypatch: pytest.MonkeyPatch, content: str, reason: str, field: str
) -> None:
    from divine_db.models.case import TestCase

    provider = MockProvider(scripted=[CompletionResult(content=content, model="mock",tokens_out=8)])
    monkeypatch.setattr(generator_service, "provider_for_credential", lambda _: provider)
    user = await api_db.seed_user(email="prd-error@example.com")
    ws = await api_db.member_workspace(user, slug="prd-error-ws")
    suite = await _project_suite(api_db, ws.id)
    await _activate_mock_llm(api_db, ws.id)
    async with api_db.client(user) as client:
        resp = await client.post("/api/v1/generators/prd", headers={"X-Workspace-Id": ws.id},
            json={"target_suite_id": suite.id, "prd_text": "提交订单"})
    events = _parse_sse(resp.text)
    assert [kind for kind, _ in events] == ["progress", "error"]
    assert events[-1][1]["reason"] == reason
    assert field in str(events[-1][1]["message"])
    async with api_db.maker() as session:
        agent = await session.scalar(select(AgentSession).where(AgentSession.workspace_id == ws.id))
        assert agent and agent.status == "error" and agent.tokens_out == 8
        assert await session.scalar(select(TestCase.id).where(TestCase.suite_id == suite.id)) is None
