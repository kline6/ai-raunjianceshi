"""确定性的进程内 LLM 服务商（M3-1）。

支撑 ``mock`` 服务商键（按工作区 LLM 配置归类为 CLOUD 层级；
见 ``apps/api/.../capabilities._provider_to_tier``）以及每个不联网
就演练代理图的测试。输出是请求的纯函数，因此
``seed`` 能让它完全可复现
（``determinism="deterministic"``）。

两种模式：

* **scripted** —— 用 ``MockProvider(scripted=[...])`` 构造，每次
  ``complete`` 弹出下一个预置的 :class:`CompletionResult`（或原始字符串）。
  供需要特定结构化 JSON 返回的图测试使用。
* **echo**（默认）—— 返回 ``"MOCK:" + sha256(last_user_msg+seed)[:16]``，
  使内容对每个输入都稳定且唯一。
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from divine_agent.providers.base import (
    ChatMessage,
    CompletionResult,
    ModelCall,
    ProviderError,
    StreamChunk,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

# 合成的每 token 价格，使 cost_usd 非零且在测试中可复现。
_MOCK_PRICE_PER_TOKEN_USD = 0.000001


def _last_user(messages: list[ChatMessage]) -> str:
    for msg in reversed(messages):
        if msg.role == "user":
            return msg.content
    return messages[-1].content if messages else ""


def _word_tokens(text: str) -> int:
    return max(1, len(text.split()))


class MockProvider:
    """确定性服务商。见模块 docstring。"""

    name = "mock"

    def __init__(self, scripted: list[CompletionResult | str] | None = None) -> None:
        self._scripted = list(scripted or [])
        self._cursor = 0

    def _deterministic(self, call: ModelCall) -> CompletionResult:
        basis = f"{_last_user(call.messages)}|seed={call.seed}|model={call.model}"
        digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]
        content = f"MOCK:{digest}"
        tokens_in = sum(_word_tokens(m.content) for m in call.messages)
        tokens_out = _word_tokens(content)
        return CompletionResult(
            content=content,
            model=call.model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=(tokens_in + tokens_out) * _MOCK_PRICE_PER_TOKEN_USD,
        )

    async def complete(self, call: ModelCall) -> CompletionResult:
        if self._scripted:
            if self._cursor >= len(self._scripted):
                raise ProviderError(
                    "MOCK_SCRIPT_EXHAUSTED",
                    f"MockProvider ran out of scripted responses after {self._cursor}",
                )
            item = self._scripted[self._cursor]
            self._cursor += 1
            if isinstance(item, str):
                tokens_out = _word_tokens(item)
                return CompletionResult(
                    content=item,
                    model=call.model,
                    tokens_in=sum(_word_tokens(m.content) for m in call.messages),
                    tokens_out=tokens_out,
                    cost_usd=tokens_out * _MOCK_PRICE_PER_TOKEN_USD,
                )
            return item
        return self._deterministic(call)

    async def stream_complete(self, call: ModelCall) -> AsyncIterator[StreamChunk]:
        result = await self.complete(call)
        for word in result.content.split(" "):
            yield StreamChunk(delta=word + " ")
        yield StreamChunk(done=True, tokens_out=result.tokens_out)

    def cost_usd(self, result: CompletionResult) -> float:
        return result.cost_usd
