"""基于 LiteLLM 的服务商 —— 一个客户端后面接 100+ 后端（M3-1）。

``litellm`` 是惰性导入的（在方法内部），因此导入本模块在 ZERO
层级零成本，测试套件也永远不需要该依赖。真正的
服务商只在工作区拥有生效的 CLOUD/LOCAL ``LLMConfig`` 且服务商
不是 ``mock`` 时才构造。

Provider-key → LiteLLM model-id 映射遵循 docs/AI_AGENT.md §3。Seed 支持
依服务商而定；LiteLLM 的 ``drop_params=True`` 会静默丢弃不支持的
参数（例如 anthropic/gemini 的 ``seed``），因此调用方总是传 seed，
交给 LiteLLM 归一。

M7-2 自动降级：若工作区设置了 ``LLMConfig.config_json.auto_downgrade_threshold_usd``
且当天花费超过它，:meth:`LiteLLMProvider.complete` 会在调用后端之前
透明地切到更便宜的模型别名。实际使用的模型
记录在返回的 :class:`CompletionResult` 里。
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlparse

from divine_agent.providers.base import (
    CompletionResult,
    LLMProvider,
    ModelCall,
    ProviderError,
    StreamChunk,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from divine_agent.providers.mock import MockProvider

_log = logging.getLogger(__name__)


class _DbSessionFactory(Protocol):
    """异步 session 工厂的最小协议（异步上下文管理器工厂）。

    定义成 Protocol，使 ``divine_agent`` 永不直接导入 SQLAlchemy ——
    具体实现（``async_sessionmaker[AsyncSession]``）只在已持有
    数据库依赖的 API 层构造。
    """

    def __call__(self) -> object:
        """返回一个产出 AsyncSession 的异步上下文管理器。"""
        ...


# LiteLLM model id 形如 ``<prefix>/<model>`` 的服务商键。
_PREFIX: dict[str, str] = {
    "anthropic": "anthropic",
    "openai": "openai",
    "gemini": "gemini",
    "groq": "groq",
    "openrouter": "openrouter",
    "azure": "azure",
    "bedrock": "bedrock",
    "vertex": "vertex_ai",
    "deepseek": "deepseek",
    "ollama": "ollama",
}
# OpenAI 兼容垫片对自定义 api_base 说 OpenAI 协议：
# 本地服务器（llamacpp/vllm/lmstudio）加上 ``custom`` —— 任何托管的
# OpenAI 兼容网关/路由（例如 LiteLLM proxy、9router），用户
# 通过 base URL + API key 指向它。``custom`` 归为 CLOUD 层级。
# ``google-vertex``（Sign in with Google）也说 OpenAI 协议，指向
# Vertex 自己的 OpenAI 兼容端点；其 base URL 里写着调用方的 GCP
# 项目和区域，来自 ``divine_core.llm_credentials``。这就是为什么
# 它在这里而不在 ``vertex`` 前缀下 —— 后者是用服务账号凭证去
# 访问 Vertex 原生 API。
# ``chatgpt`` 刻意不在此列：ChatGPT 后端提供的是 Responses
# API 而不是 chat completions，所以它有独立服务商而不是一个垫片。
_OPENAI_SHIM = frozenset({"llamacpp", "vllm", "lmstudio", "custom", "google-vertex"})

# Code Assist 后端在自己的信封里说 Gemini 负载，而
# LiteLLM 对此没有服务商 —— 见 providers/code_assist.py。
_CODE_ASSIST_PROVIDERS = frozenset({"google-codeassist", "antigravity"})

# Seed 支持见 docs/AI_AGENT.md §13.1 —— 决定重放的确定性标签。
_DETERMINISTIC_SEED = frozenset({"openai", "groq", "vllm", "llamacpp", "mock"})

# M4-1：各已校验 LOCAL 服务商的默认 base URL + 示例模型。
# 供设置 UI / CLI 预填的参考默认值；工作区仍可设置
# 自己的 ``config.base_url``。已对 Ollama、llama.cpp server、vLLM
# （OpenAI server）、LM Studio 验证过 —— 见 scripts/validate_local_tier.py。
LOCAL_TIER_DEFAULTS: dict[str, dict[str, str]] = {
    "ollama": {"base_url": "http://localhost:11434", "example_model": "llama3.1"},
    "llamacpp": {"base_url": "http://localhost:8080/v1", "example_model": "local-model"},
    "vllm": {"base_url": "http://localhost:8000/v1", "example_model": "Qwen/Qwen2.5-7B-Instruct"},
    "lmstudio": {"base_url": "http://localhost:1234/v1", "example_model": "local-model"},
}


# 端由登录推导、而非用户手输的 OpenAI 垫片服务商：
# ChatGPT 的是固定的，Vertex 的是从登录收集到的项目
# 和区域构造出来的。
_ENDPOINT_FROM_CREDENTIAL = frozenset({"chatgpt", "google-vertex", *_CODE_ASSIST_PROVIDERS})


def requires_base_url(provider: str) -> bool:
    """需要*用户*提供 base URL 时为真 —— 没有可默认的端点。

    OAuth 服务商说同样的 OpenAI 协议但不在此集合中：
    它的 base URL 来自解析后的凭证，而不是来自配置它的
    那个人。
    """
    p = provider.strip().lower()
    return p == "ollama" or (p in _OPENAI_SHIM and p not in _ENDPOINT_FROM_CREDENTIAL)


def seed_determinism(provider: str) -> str:
    """为重放元数据返回 ``"deterministic"`` 或 ``"best_effort"``（§13.1）。"""
    return "deterministic" if provider.strip().lower() in _DETERMINISTIC_SEED else "best_effort"


def normalize_openai_base_url(raw: str) -> str:
    """规范化用户提供的与 [OI] 兼容的 base URL。

    用户会把下面任意一种粘进设置，并期望它们都能用：

    * ``https://gw.example.com``            —— 裸 origin（在 ``/v1`` 下提供服务）
    * ``https://gw.example.com/``           —— 结尾斜杠
    * ``https://gw.example.com/v1``         —— 本来就对
    * ``https://gw.example.com/v1/``        —— 版本号后带斜杠
    * ``https://gw.example.com/v1/v1``      —— 版本粘了两次
    * ``https://gw.example.com/v1/chat/completions`` —— 完整端点 URL

    OpenAI 客户端会往给它的 base 后面追加 ``/chat/completions``，
    因此规范化结果总是指向资源根，绝不会
    出现重复的版本段或双写路径。带其他非空路径的 URL
    （例如挂在 ``/api/openai`` 的网关）会被原样保留
    —— 只改写悬空斜杠、``/chat/completions`` 后缀，以及
    重复的 ``/v1``。

    Ollama 的原生 API 不走这个函数：它按服务商
    区分，只有 ``_OPENAI_SHIM`` 服务商说 [OI] 路径语法。
    """
    url = raw.strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")].rstrip("/")
    while "/v1/v1" in url:
        url = url.replace("/v1/v1", "/v1", 1)
    if not urlparse(url).path:
        url = f"{url}/v1"
    return url


def to_litellm_model(provider: str, model: str) -> str:
    """把工作区服务商键 + 裸模型名映射为 LiteLLM model id。"""
    p = provider.strip().lower()
    if p in _OPENAI_SHIM:
        return f"openai/{model}"
    prefix = _PREFIX.get(p)
    if prefix is None:
        raise ProviderError("UNKNOWN_PROVIDER", f"No LiteLLM mapping for provider {provider!r}")
    return f"{prefix}/{model}"


class LiteLLMProvider:
    """真实服务商。由工作区生效的 ``LLMConfig`` 构造。

    可选的 M7-2 字段：
      ``workspace_id`` + ``db_session_factory`` —— 两者都提供时，
      服务商会在每次 ``complete()`` 调用之前查询当天花费，并在花费超过
      LLMConfig 里的 ``auto_downgrade_threshold_usd`` 时自动降级模型。
      两个字段都默认 ``None``（功能关闭），
      因此所有既有调用点不受影响。
    """

    def __init__(
        self,
        *,
        provider: str,
        api_key: str | None = None,
        base_url: str | None = None,
        workspace_id: str | None = None,
        db_session_factory: _DbSessionFactory | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 120.0,
    ) -> None:
        self.name = provider.strip().lower()
        self._api_key = api_key
        # [OI] 垫片服务商说 [OI] 路径语法，因此粘进来的 base
        # URL 会被规范化（结尾斜杠、/v1 重复、完整端点
        # 粘贴）。其他服务商的 base URL 有服务商特定语义
        # （ollama 原生 API、azure 部署），因此原样透传。
        if base_url and self.name in _OPENAI_SHIM:
            self._base_url: str | None = normalize_openai_base_url(base_url)
        else:
            self._base_url = base_url
        self._workspace_id = workspace_id
        self._db_session_factory = db_session_factory
        self._extra_headers = extra_headers
        # 不给显式超时，LiteLLM 会等它的内部默认值
        # （600s）；于是不可达的自定义端点会让连接
        # 测试以及每个依赖请求都挂住，而不是快速失败。
        self._timeout = timeout
        self._configured = False

    def _ensure_configured(self) -> None:
        """一次性设置 LiteLLM 模块全局量。惰性的 ``import litellm`` 就在这里。"""
        if self._configured:
            return
        # 其他每个方法都先经由这里碰到 litellm，因此这是
        # 唯一可能缺依赖的地方。它放在 ``cloud``
        # extra 里：没有这道守卫，跳过安装它的部署会抛
        # ModuleNotFoundError，从请求处理器里冒成 500，而不是
        # 一份可上报的「你的 LLM 不可用」答案。
        # LiteLLM 默认 DEV 模式会在首次导入时搜索并加载 .env。此时 API
        # 已在服务用户。不能让模型校验悄悄改变后续请求使用的进程配置。
        # 显式选择的 LiteLLM 模式仍由部署方决定。
        os.environ.setdefault("LITELLM_MODE", "PRODUCTION")
        try:
            import litellm
        except ImportError as exc:
            raise ProviderError(
                "LLM_DEPS_MISSING",
                "The LLM client (litellm) is not installed in this Divine runtime. "
                "Reinstall the local stack, or `pip install 'divine-agent[cloud]'`.",
            ) from exc

        litellm.drop_params = True
        self._configured = True

    def _kwargs(self, call: ModelCall) -> dict[str, object]:
        kwargs: dict[str, object] = {
            "model": to_litellm_model(self.name, call.model),
            "messages": [m.model_dump() for m in call.messages],
            "temperature": call.temperature,
            "max_tokens": call.max_tokens,
            "timeout": self._timeout,
        }
        if self._api_key:
            kwargs["api_key"] = self._api_key
        elif self.name in _OPENAI_SHIM:
            # LiteLLM 的 openai/* 路由会检查 api_key，没有就抛 OpenAIException - Missing credentials
            # 。对于不需要鉴权的自定义/本地 OpenAI 兼容端点，
            # 提供一个占位假值。
            kwargs["api_key"] = "none"
        if self._base_url:
            kwargs["api_base"] = self._base_url
        if self._extra_headers:
            kwargs["extra_headers"] = self._extra_headers
        if call.tools:
            kwargs["tools"] = call.tools
        if call.seed is not None:
            kwargs["seed"] = call.seed
        return kwargs

    async def _maybe_downgrade_model(self, model: str) -> str:
        """若触发 M7-2 自动降级则返回更便宜的模型，否则原样返回。

        仅在 ``workspace_id`` 与 ``db_session_factory`` 都已设置时生效。
        失败只记日志并吞掉，使 DB 错误永不阻塞 LLM 调用。
        """
        if self._workspace_id is None or self._db_session_factory is None:
            return model
        try:
            # 延迟导入，使 divine_agent 在 ZERO 层级不依赖 DB/API。
            from divine_api.services.cost_service import CostService, get_cheaper_model

            factory = self._db_session_factory
            ctx = factory()  # 返回异步上下文管理器
            async with ctx as session:  # type: ignore[attr-defined]
                svc = CostService(session, self._workspace_id)
                threshold = await svc.auto_downgrade_threshold()
                if threshold is None:
                    return model
                today_spend = await svc.workspace_today_spend()
                cheaper = get_cheaper_model(model, today_spend, threshold)
                return cheaper if cheaper is not None else model
        except Exception as exc:
            _log.warning("auto_downgrade check failed (using original model): %s", exc)
            return model

    async def complete(self, call: ModelCall) -> CompletionResult:
        self._ensure_configured()
        import litellm

        # M7-2：发请求之前先检查是否要自动降级。
        effective_model = await self._maybe_downgrade_model(call.model)
        effective_call = (
            call
            if effective_model == call.model
            else call.model_copy(update={"model": effective_model})
        )

        # _normalize 刻意放在 try 里：自定义的 OpenAI 兼容
        # 网关可能返回 200 但 ``choices`` 为空，或者响应体压根不是
        # OpenAI 形状，那里的 IndexError 过去会作为 500 冒到客户端，
        # 而不是一次上报的服务商失败。
        try:
            resp = await litellm.acompletion(**self._kwargs(effective_call))
            return self._normalize(resp, effective_call)
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError("PROVIDER_CALL_FAILED", str(exc)) from exc

    async def acompletion(self, **kwargs: object) -> object:
        """带服务商凭证、直接委托给 LiteLLM 的异步补全。"""
        self._ensure_configured()
        import litellm

        call_kwargs = dict(kwargs)
        if call_kwargs.get("model"):
            call_kwargs["model"] = to_litellm_model(self.name, str(call_kwargs["model"]))
        if "timeout" not in call_kwargs:
            call_kwargs["timeout"] = self._timeout
        if self._api_key and "api_key" not in call_kwargs:
            call_kwargs["api_key"] = self._api_key
        elif self.name in _OPENAI_SHIM and "api_key" not in call_kwargs:
            call_kwargs["api_key"] = "none"
        if self._base_url and "api_base" not in call_kwargs:
            call_kwargs["api_base"] = self._base_url
        if self._extra_headers and "extra_headers" not in call_kwargs:
            call_kwargs["extra_headers"] = self._extra_headers

        return await litellm.acompletion(**call_kwargs)

    def _normalize(self, resp: object, call: ModelCall) -> CompletionResult:
        import litellm

        choices = getattr(resp, "choices", [])
        choice = choices[0]
        message = choice.message
        content = message.content or ""
        usage = getattr(resp, "usage", None)
        tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "completion_tokens", 0) or 0)
        try:
            cost = float(litellm.completion_cost(completion_response=resp) or 0.0)
        except Exception:
            cost = 0.0
        raw_tool_calls = getattr(message, "tool_calls", None) or []
        tool_calls: list[dict[str, object]] = [
            {
                "id": getattr(tc, "id", ""),
                "name": getattr(getattr(tc, "function", None), "name", ""),
                "arguments": getattr(getattr(tc, "function", None), "arguments", ""),
            }
            for tc in raw_tool_calls
        ]
        return CompletionResult(
            content=content,
            model=to_litellm_model(self.name, call.model),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost,
            finish_reason=str(getattr(choice, "finish_reason", "stop") or "stop"),
            tool_calls=tool_calls,
        )

    async def stream_complete(self, call: ModelCall) -> AsyncIterator[StreamChunk]:
        self._ensure_configured()
        import litellm

        try:
            stream = await litellm.acompletion(**self._kwargs(call), stream=True)
        except Exception as exc:
            raise ProviderError("PROVIDER_CALL_FAILED", str(exc)) from exc
        async for part in stream:
            delta = getattr(part, "choices", [])[0].delta
            piece = getattr(delta, "content", None)
            if piece:
                yield StreamChunk(delta=piece)
        yield StreamChunk(done=True)

    def cost_usd(self, result: CompletionResult) -> float:
        return result.cost_usd


def get_provider(
    provider: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    workspace_id: str | None = None,
    db_session_factory: _DbSessionFactory | None = None,
    extra_headers: dict[str, str] | None = None,
    extra_body: dict[str, object] | None = None,
) -> LLMProvider:
    """工厂：``mock`` 返回 :class:`MockProvider`，否则返回基于 LiteLLM 的实现。

    这是 API/图 层使用的唯一接缝；它们自己从不按
    服务商键分支。

    参数:
        provider: LiteLLM 服务商键（例如 ``"anthropic"``、``"openai"``）。
        api_key: 解密后的 API key；本地服务商为 ``None``。
        base_url: LOCAL 层级服务商的自定义 base URL。
        workspace_id: M7-2 自动降级的工作区作用域（可选）。
        db_session_factory: M7-2 花费查询用的异步 session 工厂
            （可选）。省略时自动降级关闭。
        extra_headers: 凭证要求的逐请求头 ——
            ``chatgpt`` 服务商就是以这种方式表明自己的账号。由
            ``divine_core.llm_credentials`` 解析，绝不由调用方拼装。
        extra_body: 负载之外的请求体字段，供包一层信封的后端使用
            —— Code Assist 就是以这种方式指明其计费项目。来源同
            ``extra_headers``。
    """
    key = provider.strip().lower()
    if key == "mock":
        from divine_agent.providers.mock import MockProvider

        mock: MockProvider = MockProvider()
        return mock
    if key == "chatgpt":
        from divine_agent.providers.chatgpt_responses import ChatGptResponsesProvider

        if not base_url:
            raise ProviderError("MISSING_BASE_URL", "chatgpt needs its backend endpoint")
        return ChatGptResponsesProvider(
            provider=key,
            api_key=api_key,
            base_url=base_url,
            extra_headers=extra_headers,
        )
    if key in _CODE_ASSIST_PROVIDERS:
        from divine_agent.providers.code_assist import CodeAssistProvider

        if not base_url:
            raise ProviderError("MISSING_BASE_URL", f"{key} needs its backend endpoint")
        return CodeAssistProvider(
            provider=key,
            api_key=api_key,
            base_url=base_url,
            extra_headers=extra_headers,
            extra_body=extra_body,
        )
    return LiteLLMProvider(
        provider=provider,
        api_key=api_key,
        base_url=base_url,
        workspace_id=workspace_id,
        db_session_factory=db_session_factory,
        extra_headers=extra_headers,
    )
