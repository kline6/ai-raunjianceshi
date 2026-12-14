"""被截断的 LLM 输出必须暴露 ``LLM_OUTPUT_TRUNCATED``，绝不能静默产出零草稿。

回归：某个 OpenAI 兼容网关背后的 deepseek-v4-pro 把推理写进
``content``，撞上默认的 4096 token 上限（``finish_reason="length"``），
PRD 生成器返回 0 个用例且不报错。
"""

from __future__ import annotations

import json

import pytest
from divine_agent.generators.mcp_discovery import McpDiscoveryGenerator
from divine_agent.generators.openapi_enrich import OpenApiEnricher
from divine_agent.generators.prd import PrdGenerator
from divine_agent.generators.url_semantic import UrlSemanticGenerator
from divine_agent.graphs._util import GENERATION_MAX_TOKENS, TRUNCATED
from divine_agent.providers.base import CompletionResult, ModelCall
from divine_agent.providers.mock import MockProvider
from divine_shared.domain.enums import TargetKind

_CUT = "We need answer in JSON only. Let's reason about the login flow...\nSteps:\n- action:"
_FULL = json.dumps({"cases": [{"title": "Login ok", "steps": [{"action": "a", "expected": "b"}]}]})


class _Recording(MockProvider):
    """带脚本的 provider，同时记录它收到的 ModelCall。"""

    def __init__(self, content: str, finish_reason: str) -> None:
        super().__init__(
            scripted=[CompletionResult(content=content, model="m", finish_reason=finish_reason)]
        )
        self.calls: list[ModelCall] = []

    async def complete(self, call: ModelCall) -> CompletionResult:
        self.calls.append(call)
        return await super().complete(call)


async def _run_all(provider: MockProvider) -> list[str | None]:
    prd = await PrdGenerator(provider, model="m").run("User can log in")
    url = await UrlSemanticGenerator(provider, model="m").run("https://x.test", "log in")
    mcp = await McpDiscoveryGenerator(provider, model="m").run(
        [{"name": "login", "description": "Log in"}],
        target_kind=TargetKind.CUSTOM,
        mcp_provider_name="custom-mcp",
    )
    enrich = await OpenApiEnricher(provider, model="m").enrich(["POST /login"])
    return [prd.error, url.error, mcp.error, enrich.error]


@pytest.mark.asyncio
async def test_every_llm_generator_reports_truncation() -> None:
    provider = MockProvider(
        scripted=[CompletionResult(content=_CUT, model="m", finish_reason="length")] * 4
    )
    assert await _run_all(provider) == [TRUNCATED] * 4


@pytest.mark.asyncio
async def test_length_stop_with_complete_json_keeps_drafts() -> None:
    # 上限是在 JSON 闭合之后才撞上的：草稿可用，不算错误。
    provider = MockProvider(
        scripted=[CompletionResult(content=_FULL, model="m", finish_reason="length")] * 4
    )
    assert await _run_all(provider) == [None] * 4


@pytest.mark.asyncio
async def test_generation_requests_raised_output_cap() -> None:
    provider = _Recording(_FULL, "stop")
    result = await PrdGenerator(provider, model="m").run("User can log in")
    assert result.error is None
    assert provider.calls[0].max_tokens == GENERATION_MAX_TOKENS == 8192
