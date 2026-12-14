"""M3-1 provider 层测试。只测 mock 与纯映射 —— 不碰网络、不碰 litellm。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from divine_agent.providers.base import ChatMessage, CompletionResult, ModelCall, ProviderError
from divine_agent.providers.litellm_router import (
    LiteLLMProvider,
    get_provider,
    normalize_openai_base_url,
    seed_determinism,
    to_litellm_model,
)
from divine_agent.providers.mock import MockProvider


def _call(text: str = "hello world", *, seed: int | None = None) -> ModelCall:
    return ModelCall(
        model="mock-1",
        messages=[ChatMessage(role="user", content=text)],
        seed=seed,
    )


@pytest.mark.asyncio
async def test_mock_is_deterministic_per_input() -> None:
    p = MockProvider()
    a = await p.complete(_call("same input", seed=7))
    b = await MockProvider().complete(_call("same input", seed=7))
    assert a.content == b.content
    assert a.content.startswith("MOCK:")


@pytest.mark.asyncio
async def test_mock_varies_with_input_and_seed() -> None:
    p = MockProvider()
    base = (await p.complete(_call("x", seed=1))).content
    assert base != (await MockProvider().complete(_call("y", seed=1))).content
    assert base != (await MockProvider().complete(_call("x", seed=2))).content


@pytest.mark.asyncio
async def test_mock_cost_and_tokens_nonzero() -> None:
    res = await MockProvider().complete(_call("a few words here"))
    assert res.tokens_in > 0
    assert res.tokens_out > 0
    assert res.cost_usd > 0


@pytest.mark.asyncio
async def test_mock_scripted_responses_in_order() -> None:
    scripted: list[CompletionResult | str] = [
        "first",
        CompletionResult(content="second", model="mock-1"),
    ]
    p = MockProvider(scripted=scripted)
    assert (await p.complete(_call())).content == "first"
    assert (await p.complete(_call())).content == "second"
    with pytest.raises(ProviderError) as exc:
        await p.complete(_call())
    assert exc.value.code == "MOCK_SCRIPT_EXHAUSTED"


@pytest.mark.asyncio
async def test_mock_stream_concatenates_to_content() -> None:
    p = MockProvider()
    streamed = ""
    done_seen = False
    async for chunk in p.stream_complete(_call("stream me")):
        streamed += chunk.delta
        done_seen = done_seen or chunk.done
    assert done_seen
    assert streamed.strip() == (await MockProvider().complete(_call("stream me"))).content


@pytest.mark.parametrize(
    ("provider", "model", "expected"),
    [
        ("anthropic", "claude-sonnet-4-5", "anthropic/claude-sonnet-4-5"),
        ("openai", "gpt-4o", "openai/gpt-4o"),
        ("vertex", "gemini-1.5-pro", "vertex_ai/gemini-1.5-pro"),
        ("vllm", "qwen2.5", "openai/qwen2.5"),
        ("lmstudio", "local-model", "openai/local-model"),
        # M4-1：全部四个已校验的 LOCAL 服务商
        ("ollama", "llama3.1", "ollama/llama3.1"),
        ("llamacpp", "local-model", "openai/local-model"),
        # 用 Google 登录会打到 Vertex 的 OpenAI 兼容端点，那是与上面
        # ``vertex`` 服务账号路径不同的另一个面。
        ("google-vertex", "google/gemini-2.5-pro", "openai/google/gemini-2.5-pro"),
    ],
)
def test_to_litellm_model_mapping(provider: str, model: str, expected: str) -> None:
    assert to_litellm_model(provider, model) == expected


def test_chatgpt_does_not_ask_the_user_for_a_base_url() -> None:
    """它的端点来自解析出的凭证，而不是设置表单。"""
    from divine_agent.providers.litellm_router import requires_base_url

    assert requires_base_url("chatgpt") is False


def test_extra_headers_reach_the_completion_call() -> None:
    """需要请求头的凭证会把它加到请求上。"""
    from divine_agent.providers.litellm_router import LiteLLMProvider

    provider = LiteLLMProvider(
        provider="google-vertex",
        api_key="access-token",
        base_url="https://us-central1-aiplatform.example/v1/x/openapi",
        extra_headers={"x-example": "1"},
    )
    kwargs = provider._kwargs(_call("hi"))

    assert kwargs["model"] == "openai/mock-1"
    assert kwargs["api_key"] == "access-token"
    assert kwargs["api_base"] == "https://us-central1-aiplatform.example/v1/x/openapi"
    assert kwargs["extra_headers"] == {"x-example": "1"}


def test_chatgpt_is_not_a_litellm_provider_any_more() -> None:
    """它提供的是 Responses API，把它映射到 chat completions 就是那个 bug。

    ``get_provider`` 会把它路由到自己的类；不该有任何东西走到这里。
    """
    with pytest.raises(ProviderError) as exc:
        to_litellm_model("chatgpt", "gpt-5.6")
    assert exc.value.code == "UNKNOWN_PROVIDER"


def test_no_extra_headers_stay_out_of_the_call() -> None:
    """API-key 服务商必须发出与从前完全一致的内容。"""
    from divine_agent.providers.litellm_router import LiteLLMProvider

    provider = LiteLLMProvider(provider="openai", api_key="sk-1")
    assert "extra_headers" not in provider._kwargs(_call("hi"))


@pytest.mark.parametrize("provider", ["ollama", "llamacpp", "vllm", "lmstudio"])
def test_local_providers_require_base_url(provider: str) -> None:
    from divine_agent.providers.litellm_router import LOCAL_TIER_DEFAULTS, requires_base_url

    assert requires_base_url(provider) is True
    assert provider in LOCAL_TIER_DEFAULTS
    assert LOCAL_TIER_DEFAULTS[provider]["base_url"].startswith("http")


@pytest.mark.parametrize("provider", ["anthropic", "openai", "gemini", "google-vertex"])
def test_cloud_providers_do_not_require_base_url(provider: str) -> None:
    from divine_agent.providers.litellm_router import requires_base_url

    assert requires_base_url(provider) is False


def test_to_litellm_model_rejects_unknown() -> None:
    with pytest.raises(ProviderError) as exc:
        to_litellm_model("not-a-provider", "x")
    assert exc.value.code == "UNKNOWN_PROVIDER"


@pytest.mark.parametrize(
    ("provider", "expected"),
    [
        ("openai", "deterministic"),
        ("groq", "deterministic"),
        ("mock", "deterministic"),
        ("anthropic", "best_effort"),
        ("gemini", "best_effort"),
    ],
)
def test_seed_determinism(provider: str, expected: str) -> None:
    assert seed_determinism(provider) == expected


@pytest.mark.parametrize(("explicit", "expected"), [(None, "PRODUCTION"), ("DEV", "DEV")])
def test_lazy_provider_import_default_does_not_reload_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, explicit: str | None, expected: str
) -> None:
    """捕获首次导入时的模式而非调用结束时的值。不需要安装服务商依赖。"""
    (tmp_path / "litellm.py").write_text(
        'import os\nmode_on_import = os.getenv("LITELLM_MODE", "DEV")\n', encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    with patch.dict(sys.modules), patch.dict(os.environ):
        sys.modules.pop("litellm", None)
        os.environ.pop("LITELLM_MODE", None)
        if explicit is not None:
            os.environ["LITELLM_MODE"] = explicit
        LiteLLMProvider(provider="ollama")._ensure_configured()
        assert sys.modules["litellm"].mode_on_import == expected


def test_get_provider_returns_mock_for_mock_key() -> None:
    assert isinstance(get_provider("mock"), MockProvider)


def test_get_provider_returns_litellm_for_cloud_key() -> None:
    p = get_provider("anthropic", api_key="sk-test")
    assert isinstance(p, LiteLLMProvider)
    assert p.name == "anthropic"


# --- 自定义 [OI] 兼容端点：base URL 归一化（根因 #1） ---


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # 裸域名： [OI] 客户端会自己拼 /chat/completions，所以 base
        # 必须写到资源根，而不是服务器根。
        ("https://gw.example.com", "https://gw.example.com/v1"),
        # 末尾斜杠必须不能存活（否则会产生 //chat/completions）。
        ("https://gw.example.com/", "https://gw.example.com/v1"),
        # 本来就正确的形式原样透传。
        ("https://gw.example.com/v1", "https://gw.example.com/v1"),
        ("https://gw.example.com/v1/", "https://gw.example.com/v1"),
        # 版本号被粘了两次：经典的「版本化反向代理后面的自建
        # 网关」粘贴方式。
        ("https://gw.example.com/v1/v1", "https://gw.example.com/v1"),
        ("https://gw.example.com/v1/v1/", "https://gw.example.com/v1"),
        # 用户直接把 curl 示例里的完整端点 URL 粘进来。
        ("https://gw.example.com/v1/chat/completions", "https://gw.example.com/v1"),
        ("https://gw.example.com/v1/chat/completions/", "https://gw.example.com/v1"),
        # 挂在非默认路径上的网关会被逐字尊重。
        ("https://gw.example.com/api/openai", "https://gw.example.com/api/openai"),
        ("https://gw.example.com/api/openai/", "https://gw.example.com/api/openai"),
    ],
)
def test_normalize_openai_base_url(raw: str, expected: str) -> None:
    assert normalize_openai_base_url(raw) == expected


def test_custom_provider_normalizes_base_url_into_kwargs() -> None:
    p = LiteLLMProvider(provider="custom", base_url="https://gw.example.com/v1/")
    kwargs = p._kwargs(_call())
    assert kwargs["api_base"] == "https://gw.example.com/v1"


def test_custom_provider_timeout_reaches_kwargs() -> None:
    """不可达的端点必须快速失败，而不是卡在客户端默认超时上。"""
    p = LiteLLMProvider(provider="custom", base_url="https://gw.example.com/v1", timeout=7.5)
    kwargs = p._kwargs(_call())
    assert kwargs["timeout"] == 7.5


def test_non_openai_shim_base_url_is_passed_through() -> None:
    """Ollama 的原生 API 不符合 [OI] 路径语法；绝不重写。"""
    p = LiteLLMProvider(provider="ollama", base_url="http://localhost:11434")
    kwargs = p._kwargs(_call())
    assert kwargs["api_base"] == "http://localhost:11434"
