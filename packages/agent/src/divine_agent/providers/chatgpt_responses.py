"""ChatGPT 套餐服务商 —— 走 Responses API，不是 chat completions。

用 ChatGPT 登录并把结果花在订阅上的方式，打到的是 Codex
所对话的那个后端，而那个后端接受的是 **Responses API**：
``POST {base}/responses`` 并用 ``input`` 条目，而不是
``POST {base}/chat/completions`` 配 ``messages``。走 OpenAI 兼容层
会让它指向那个后端并不提供的路径。

下面的形状遵循 ``codex-rs``：请求键见
``codex-rs/codex-api/src/common.rs`` 里的 ``CompactionInput``，条目形状见
``codex-rs/protocol/src/models.rs`` 里的 ``ResponseItem`` /
``ContentItem``。它们与公开的 Responses API 一致，而这正是 Codex 在说的协议。

和 ChatGPT 后端本身一样，这些都不是有文档的公开接口 ——
见设置页所载的风险提示。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx

from divine_agent.providers.base import (
    ChatMessage,
    CompletionResult,
    ModelCall,
    ProviderError,
    StreamChunk,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_TIMEOUT = 120.0
#: 后端只把 ChatGPT 套餐权限授予 Codex 形状的客户端，
#: 并且是从这个头而不是 user agent 读取它是哪一种。
_ORIGINATOR = "codex_cli_rs"
#: ``instructions`` 不能为空，而没有 system 回合的 ModelCall
#: 就会让它保持为空。
_DEFAULT_INSTRUCTIONS = "You are a helpful coding assistant."
#: assistant 回合携带 output_text；调用方发送的一切都是 input_text。
_OUTPUT_ROLES = frozenset({"assistant"})


class ChatGptResponsesProvider:
    """用订阅凭证调用 ChatGPT 后端。"""

    def __init__(
        self,
        *,
        provider: str,
        api_key: str | None,
        base_url: str,
        extra_headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = provider.strip().lower()
        self._token = api_key or ""
        self._base_url = base_url.rstrip("/")
        # 携带 chatgpt-account-id，从存储的凭证中解析而来。
        self._headers = dict(extra_headers or {})
        self._transport = transport

    def _request_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "originator": _ORIGINATOR,
            **self._headers,
        }

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport)

    @staticmethod
    def _status_error(status_code: int, body: str | None) -> ProviderError:
        """为非 2xx 的后端响应构造服务商失败。

        后端的 JSON 错误体（``error.message``，不是 JSON 时用原始
        文本）会点明真正的原因 —— 无权使用的模型 slug、
        套餐限制、格式错误的负载 —— 因此原样透出，
        而不是只给一个状态码，读起来像无解的神秘失败。
        """
        detail = ""
        if body:
            try:
                parsed = json.loads(body)
            except ValueError:
                # 不是 JSON：原始文本本身就是最有信息量的东西
                # 后端发来的，因此它成为下面的 detail。
                parsed = None
            if isinstance(parsed, dict):
                err = parsed.get("error")
                if isinstance(err, dict) and isinstance(err.get("message"), str):
                    detail = err["message"]
                elif not isinstance(err, dict) and isinstance(parsed.get("detail"), str):
                    detail = parsed["detail"]
            if not detail:
                detail = body.strip()[:300]
        suffix = f": {detail}" if detail else ""
        code = "PROVIDER_AUTH" if status_code in (401, 403) else "PROVIDER_CALL_FAILED"
        return ProviderError(code, f"chatgpt returned status {status_code}{suffix}")

    async def complete(self, call: ModelCall) -> CompletionResult:
        async with self._client() as client:
            try:
                response = await client.post(
                    f"{self._base_url}/responses",
                    headers=self._request_headers(),
                    json=build_payload(call, stream=False),
                )
            except httpx.HTTPError as exc:
                raise ProviderError("PROVIDER_CALL_FAILED", str(exc)) from exc

        if response.status_code >= 400:
            raise self._status_error(response.status_code, response.text)
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError("PROVIDER_CALL_FAILED", "backend returned non-JSON") from exc

        text, tool_calls = read_output(body if isinstance(body, dict) else {})
        usage = body.get("usage") if isinstance(body, dict) else None
        usage_map: dict[str, Any] = usage if isinstance(usage, dict) else {}
        return CompletionResult(
            content=text,
            model=call.model,
            tokens_in=_as_int(usage_map.get("input_tokens")),
            tokens_out=_as_int(usage_map.get("output_tokens")),
            # 订阅消耗的是套餐额度，不是按量计费的 API 账单。
            cost_usd=0.0,
            finish_reason="tool_calls" if tool_calls else "stop",
            tool_calls=tool_calls,
        )

    async def stream_complete(self, call: ModelCall) -> AsyncIterator[StreamChunk]:
        async with self._client() as client:
            try:
                async with client.stream(
                    "POST",
                    f"{self._base_url}/responses",
                    headers=self._request_headers(),
                    json=build_payload(call, stream=True),
                ) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode(errors="replace")
                        raise self._status_error(response.status_code, body)
                    async for line in response.aiter_lines():
                        event = _sse_payload(line)
                        if event is None:
                            continue
                        # Responses 流是带类型的事件流；只有
                        # 文本增量是内容，其余都是记账信息。
                        if event.get("type") == "response.output_text.delta":
                            delta = event.get("delta")
                            if isinstance(delta, str) and delta:
                                yield StreamChunk(delta=delta)
            except httpx.HTTPError as exc:
                raise ProviderError("PROVIDER_CALL_FAILED", str(exc)) from exc
        yield StreamChunk(done=True)

    def cost_usd(self, result: CompletionResult) -> float:
        return result.cost_usd


# --- 负载翻译 ---------------------------------------------------------------


def build_payload(call: ModelCall, *, stream: bool) -> dict[str, object]:
    """把 :class:`ModelCall` 翻译成 Responses API 请求。"""
    # 系统文本在这里是独立字段，不是 input 里的一个回合。
    instructions = "\n\n".join(m.content for m in call.messages if m.role == "system" and m.content)
    payload: dict[str, object] = {
        "model": call.model,
        "input": _input_items(call.messages),
        "stream": stream,
        "instructions": instructions or _DEFAULT_INSTRUCTIONS,
        # 后端自己不保存对话，并会拒绝要求它保存的
        # 请求；调用方每回合都要重放完整历史。
        "store": False,
        "include": [],
    }
    tools = _tools(call.tools)
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
        payload["parallel_tool_calls"] = True
    return payload


def _input_items(messages: list[ChatMessage]) -> list[dict[str, object]]:
    """消息条目，不含作为 instructions 传输的系统文本。

    ``tool`` 消息降级为用户回合：重建 ``function_call_output``
    需要它所回答的那次调用的 id，而
    :class:`ChatMessage` 只带一个 role 和一个字符串。这是接口的
    限制，而非疏漏 —— Code Assist 服务商撞的是同一堵墙。
    """
    items: list[dict[str, object]] = []
    for message in messages:
        if message.role == "system" or not message.content:
            continue
        kind = "output_text" if message.role in _OUTPUT_ROLES else "input_text"
        items.append(
            {
                "type": "message",
                "role": "assistant" if message.role == "assistant" else "user",
                "content": [{"type": kind, "text": message.content}],
            }
        )
    return items


def _tools(tools: list[dict[str, object]] | None) -> list[dict[str, object]]:
    """把 OpenAI chat 形状的工具摊平成 Responses API 的扁平形状。"""
    if not tools:
        return []
    flattened: list[dict[str, object]] = []
    for tool in tools:
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        if not isinstance(fn, dict):
            continue
        name = fn.get("name")
        if not isinstance(name, str) or not name:
            continue
        entry: dict[str, object] = {"type": "function", "name": name}
        description = fn.get("description")
        if isinstance(description, str) and description:
            entry["description"] = description
        parameters = fn.get("parameters")
        if isinstance(parameters, dict):
            entry["parameters"] = parameters
        flattened.append(entry)
    return flattened


def read_output(body: dict[str, Any]) -> tuple[str, list[dict[str, object]]]:
    """从 Responses API 响应体里取出 ``(text, tool_calls)``。"""
    output = body.get("output")
    if not isinstance(output, list):
        return "", []

    texts: list[str] = []
    tool_calls: list[dict[str, object]] = []
    for item in output:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "message":
            for part in item.get("content") or []:
                if isinstance(part, dict) and part.get("type") == "output_text":
                    text = part.get("text")
                    if isinstance(text, str) and text:
                        texts.append(text)
        elif kind == "function_call":
            name = item.get("name")
            if isinstance(name, str) and name:
                arguments = item.get("arguments")
                tool_calls.append(
                    {
                        "id": item.get("call_id") if isinstance(item.get("call_id"), str) else "",
                        "name": name,
                        # 这个 API 上它已经是 JSON 字符串，与 Gemini 不同。
                        "arguments": arguments if isinstance(arguments, str) else "{}",
                    }
                )
    return "".join(texts), tool_calls


def _sse_payload(line: str) -> dict[str, Any] | None:
    if not line.startswith("data:"):
        return None
    raw = line[len("data:") :].strip()
    if not raw or raw == "[DONE]":
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _as_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return int(value)
