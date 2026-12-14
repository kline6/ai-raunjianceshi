"""与服务商无关的 LLM 调用契约（M3-1）。

各图（M3-4）与 API 的 LLM 配置服务（M3-2）都只对
:class:`LLMProvider` 说话 —— 绝不直接对 LiteLLM。存在两个实现：
``LiteLLMProvider``（真实，100+ 后端）与 ``MockProvider``（确定性、
无网络），后者用于 ZERO/`mock` 层级与整套测试。

这里不导入 ``litellm`` —— 本模块在 ZERO 层级可安全导入。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class ChatMessage(BaseModel):
    """聊天补全中的一个回合。``role`` → system|user|assistant|tool。"""

    role: str
    content: str


class ModelCall(BaseModel):
    """单次补全请求，与服务商无关。

    ``seed`` 是尽力而为：不支持它的服务商（anthropic、gemini）
    会经 LiteLLM 的 ``drop_params=True`` 静默丢弃。``cache_control`` 在后端
    支持时启用 Anthropic 的 prompt 缓存头。
    """

    model: str
    messages: list[ChatMessage]
    temperature: float = 0.2
    max_tokens: int = 4096
    tools: list[dict[str, object]] | None = None
    seed: int | None = None
    cache_control: bool = True


class CompletionResult(BaseModel):
    """跨服务商共用的规范化补全响应。"""

    content: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    finish_reason: str = "stop"
    tool_calls: list[dict[str, object]] = Field(default_factory=list)


class StreamChunk(BaseModel):
    """一个流式增量。``done`` 标记最后一块（携带用量）。"""

    delta: str = ""
    done: bool = False
    tokens_out: int = 0


@runtime_checkable
class LLMProvider(Protocol):
    """每个服务商都实现的接口。Name 是规范的服务商键。"""

    name: str

    async def complete(self, call: ModelCall) -> CompletionResult: ...

    def stream_complete(self, call: ModelCall) -> AsyncIterator[StreamChunk]: ...

    def cost_usd(self, result: CompletionResult) -> float: ...


class ProviderError(RuntimeError):
    """服务商调用失败（鉴权、网络、模型不对）时抛出。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
