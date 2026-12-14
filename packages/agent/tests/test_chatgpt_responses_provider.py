"""ChatGPT-plan 服务商测试 —— 走 Responses API，不是 chat completions。"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest
from divine_agent.providers.base import ChatMessage, ModelCall, ProviderError
from divine_agent.providers.chatgpt_responses import ChatGptResponsesProvider, build_payload


def _call(**over: object) -> ModelCall:
    base: dict[str, object] = {
        "model": "gpt-5.6",
        "messages": [ChatMessage(role="user", content="hi")],
    }
    return ModelCall(**{**base, **over})


def _provider(handler: Callable[[httpx.Request], httpx.Response]) -> ChatGptResponsesProvider:
    return ChatGptResponsesProvider(
        provider="chatgpt",
        api_key="access-token",
        base_url="https://chatgpt.example/backend-api/codex",
        extra_headers={"chatgpt-account-id": "acc_1"},
        transport=httpx.MockTransport(handler),
    )


def _answer(text: str = "hello") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": 9, "output_tokens": 4},
        },
    )


@pytest.mark.asyncio
async def test_it_posts_to_responses_not_chat_completions() -> None:
    """关键点：后端只提供其中一条路径，不提供另一条。"""
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/responses")
        assert "/chat/completions" not in str(request.url)
        assert request.headers["chatgpt-account-id"] == "acc_1"
        assert request.headers["originator"] == "codex_cli_rs"
        seen.update(json.loads(request.content))
        return _answer()

    await _provider(handler).complete(_call())

    assert seen["model"] == "gpt-5.6"
    assert seen["stream"] is False
    # 后端是无状态的，会拒绝要求它记住上下文的请求。
    assert seen["store"] is False
    assert seen["include"] == []
    # 用 `input` 项，不是 `messages`。
    assert "messages" not in seen
    assert seen["input"] == [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}
    ]


def test_system_text_travels_as_instructions() -> None:
    payload = build_payload(
        _call(
            messages=[
                ChatMessage(role="system", content="be brief"),
                ChatMessage(role="user", content="hi"),
            ]
        ),
        stream=False,
    )
    assert payload["instructions"] == "be brief"
    assert len(payload["input"]) == 1  # type: ignore[arg-type]


def test_instructions_are_never_empty() -> None:
    """后端拒绝空的 `instructions`，而一次调用可能完全没有 system 轮次。"""
    payload = build_payload(_call(messages=[ChatMessage(role="user", content="hi")]), stream=False)
    assert payload["instructions"]


def test_an_assistant_turn_carries_output_text() -> None:
    """这个 API 上输入与输出部件的类型不同。"""
    payload = build_payload(
        _call(
            messages=[
                ChatMessage(role="user", content="q"),
                ChatMessage(role="assistant", content="a"),
            ]
        ),
        stream=False,
    )
    items = payload["input"]
    assert items[0]["content"][0]["type"] == "input_text"  # type: ignore[index]
    assert items[1]["content"][0]["type"] == "output_text"  # type: ignore[index]
    assert items[1]["role"] == "assistant"  # type: ignore[index]


def test_tools_are_flat_here_not_nested_under_function() -> None:
    """chat API 把它们嵌套起来；Responses API 不嵌套。"""
    payload = build_payload(
        _call(
            tools=[
                {
                    "type": "function",
                    "function": {"name": "get_case", "parameters": {"type": "object"}},
                }
            ]
        ),
        stream=False,
    )
    assert payload["tools"] == [
        {"type": "function", "name": "get_case", "parameters": {"type": "object"}}
    ]


@pytest.mark.asyncio
async def test_usage_uses_this_apis_field_names() -> None:
    """这里叫 input_tokens/output_tokens，不是 prompt_tokens/completion_tokens。"""
    result = await _provider(lambda r: _answer("done")).complete(_call())

    assert result.content == "done"
    assert result.tokens_in == 9
    assert result.tokens_out == 4
    # 订阅套餐，不是按量计费的 API。
    assert result.cost_usd == 0.0


@pytest.mark.asyncio
async def test_a_function_call_item_becomes_a_tool_call() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "ok"}]},
                    {
                        "type": "function_call",
                        "call_id": "call_1",
                        "name": "get_case",
                        "arguments": '{"id":"c-1"}',
                    },
                ]
            },
        )

    result = await _provider(handler).complete(_call())

    assert result.content == "ok"
    # 这个 API 上它本来就是 JSON 字符串，所以原样透传。
    assert result.tool_calls == [{"id": "call_1", "name": "get_case", "arguments": '{"id":"c-1"}'}]
    assert result.finish_reason == "tool_calls"


@pytest.mark.asyncio
async def test_streaming_reads_only_the_text_delta_events() -> None:
    """流是一串带类型的事件；其中大部分是记账信息。"""

    def handler(request: httpx.Request) -> httpx.Response:
        body = "\n".join(
            [
                'data: {"type":"response.created"}',
                "",
                'data: {"type":"response.output_text.delta","delta":"Hel"}',
                "",
                'data: {"type":"response.output_text.delta","delta":"lo"}',
                "",
                'data: {"type":"response.completed"}',
                "",
                "data: [DONE]",
                "",
            ]
        )
        return httpx.Response(200, text=body)

    chunks = [c async for c in _provider(handler).stream_complete(_call())]

    assert "".join(c.delta for c in chunks) == "Hello"
    assert chunks[-1].done is True


@pytest.mark.asyncio
async def test_a_rejected_credential_is_reported_as_auth() -> None:
    def denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "expired"})

    with pytest.raises(ProviderError) as err:
        await _provider(denied).complete(_call())
    assert err.value.code == "PROVIDER_AUTH"


@pytest.mark.asyncio
async def test_error_body_message_is_surfaced_not_just_status() -> None:
    """400 必须点明原因（例如模型未授权），而不是光秃秃的 'status 400'。"""

    def denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": {"message": "model gpt-5.5 is not eligible for this plan"}}
        )

    with pytest.raises(ProviderError) as err:
        await _provider(denied).complete(_call())
    assert err.value.code == "PROVIDER_CALL_FAILED"
    assert "model gpt-5.5 is not eligible for this plan" in err.value.message
    assert "400" in err.value.message


def test_status_error_falls_back_to_non_json_body() -> None:
    err = ChatGptResponsesProvider._status_error(502, "<html>Bad Gateway</html>")
    assert "Bad Gateway" in err.message
    assert err.code == "PROVIDER_CALL_FAILED"


def test_status_error_without_body_still_names_the_status() -> None:
    err = ChatGptResponsesProvider._status_error(500, None)
    assert err.message == "chatgpt returned status 500"
