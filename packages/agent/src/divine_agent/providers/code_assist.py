"""Code Assist 服务商 —— 登录态背后的 Gemini，而不是密钥。

LiteLLM 到不了这个后端。它的 Gemini 服务商把请求发到
``…/models/{model}:generateContent``，模型在 URL 里；Code Assist
收的是 ``…/v1internal:generateContent``，模型放在一个同时
指明计费项目的信封里::

    {**envelope, "model": "gemini-2.5-pro", "request": {<GenerateContentRequest>}}

本类刻意不关心自己对话的是 *哪一个* Code Assist 产品。
Gemini Code Assist 与 Antigravity 在 host、凭证与两个
信封字段上不同，而这些都通过解析后的凭证到达 —— 因此这里
只有一个服务商，而不是两个。``divine_agent`` 也不依赖
``divine_core``，正是这一点让该分离成为承重结构，
而不只是整洁。

Gemini 负载形状遵循 https://ai.google.dev/api/generate-content。
"""

from __future__ import annotations

import json
import time
import uuid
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
#: Gemini 把 assistant 回合叫作 "model"；发 "assistant" 会被拒绝。
_ROLE_MAP = {"user": "user", "assistant": "model", "tool": "user", "system": "system"}
#: 产品使用 agent 方言（Antigravity）时会设置的 envelope 键。
#: 它的后端需要请求 id 和逐调用标签，而普通 Code Assist
#: 既不发送也不接受，因此正是它在这两种形状之间做选择 ——
#: 如模块所述，服务商始终不关心自己是哪个产品。
_AGENT_REQUEST_TYPE = "requestType"


class CodeAssistProvider:
    """用某个工作区存储的凭证调用 Code Assist 后端。"""

    def __init__(
        self,
        *,
        provider: str,
        api_key: str | None,
        base_url: str,
        extra_headers: dict[str, str] | None = None,
        extra_body: dict[str, object] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = provider.strip().lower()
        self._token = api_key or ""
        self._base_url = base_url.rstrip("/")
        self._headers = dict(extra_headers or {})
        #: ``project`` 以及该产品放在它旁边的其他东西。
        self._envelope = dict(extra_body or {})
        self._transport = transport

    # --- 请求 -------------------------------------------------------------------

    def _payload(self, call: ModelCall) -> dict[str, object]:
        """把 Gemini 请求包进 Code Assist 信封。"""
        agent_dialect = _AGENT_REQUEST_TYPE in self._envelope
        request = build_request(call, agent_dialect=agent_dialect)
        payload: dict[str, object] = {
            **self._envelope,
            "model": call.model,
            "request": request,
        }
        if agent_dialect:
            # 后端会拒绝不表明自身身份的 agent 请求；
            # 该 id 是逐调用的，因此无法放在存储的信封里。
            payload["requestId"] = f"agent/divine/{time.time_ns() // 1_000_000}/{uuid.uuid4().hex}"
        return payload

    def _request_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            **self._headers,
        }

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport)

    # --- 补全 -------------------------------------------------------------------

    async def complete(self, call: ModelCall) -> CompletionResult:
        async with self._client() as client:
            try:
                response = await client.post(
                    f"{self._base_url}/v1internal:generateContent",
                    headers=self._request_headers(),
                    json=self._payload(call),
                )
            except httpx.HTTPError as exc:
                raise ProviderError("PROVIDER_CALL_FAILED", str(exc)) from exc

        if response.status_code >= 400:
            raise ProviderError(
                "PROVIDER_AUTH" if response.status_code in (401, 403) else "PROVIDER_CALL_FAILED",
                f"{self.name} returned status {response.status_code}",
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError("PROVIDER_CALL_FAILED", "backend returned non-JSON") from exc
        return self._normalize(body if isinstance(body, dict) else {}, call)

    def _normalize(self, body: dict[str, Any], call: ModelCall) -> CompletionResult:
        text, tool_calls, finish = read_candidate(body)
        usage = body.get("usageMetadata")
        usage_map: dict[str, Any] = usage if isinstance(usage, dict) else {}
        return CompletionResult(
            content=text,
            model=call.model,
            tokens_in=_as_int(usage_map.get("promptTokenCount")),
            tokens_out=_as_int(usage_map.get("candidatesTokenCount")),
            # 基于配额，而不是按 token 计量。这里正确答案是零，
            # 而不是一个没人填的值。
            cost_usd=0.0,
            finish_reason=finish,
            tool_calls=tool_calls,
        )

    # --- 流式 -------------------------------------------------------------------

    async def stream_complete(self, call: ModelCall) -> AsyncIterator[StreamChunk]:
        payload = self._payload(call)
        url = f"{self._base_url}/v1internal:streamGenerateContent?alt=sse"
        async with self._client() as client:
            try:
                async with client.stream(
                    "POST", url, headers=self._request_headers(), json=payload
                ) as response:
                    if response.status_code >= 400:
                        raise ProviderError(
                            "PROVIDER_CALL_FAILED",
                            f"{self.name} returned status {response.status_code}",
                        )
                    async for line in response.aiter_lines():
                        chunk = _sse_payload(line)
                        if chunk is None:
                            continue
                        text, _, _ = read_candidate(chunk)
                        if text:
                            yield StreamChunk(delta=text)
            except httpx.HTTPError as exc:
                raise ProviderError("PROVIDER_CALL_FAILED", str(exc)) from exc
        yield StreamChunk(done=True)

    def cost_usd(self, result: CompletionResult) -> float:
        return result.cost_usd


# --- 负载翻译 ---------------------------------------------------------------


def build_request(call: ModelCall, *, agent_dialect: bool = False) -> dict[str, object]:
    """把 :class:`ModelCall` 翻译成 Gemini 的 ``GenerateContentRequest``。

    ``agent_dialect`` 补上 Antigravity 后端需要、而普通 Code Assist
    不接受的两个字段：标明模型族的路由标签，以及
    一个会话 id。该 id 每次调用都是新的 —— 参考客户端以
    相同方式从逐请求的键推导 —— 因此它标识的是这次调用，而不是一条会话线程。
    """
    request: dict[str, object] = {
        "contents": _contents(call.messages),
        "generationConfig": {
            "temperature": call.temperature,
            "maxOutputTokens": call.max_tokens,
        },
    }
    system = "\n\n".join(m.content for m in call.messages if m.role == "system" and m.content)
    if system:
        # 系统文本在这里是独立字段，不是对话里的一个回合。
        request["systemInstruction"] = {"role": "user", "parts": [{"text": system}]}
    declarations = _function_declarations(call.tools)
    if declarations:
        request["tools"] = [{"functionDeclarations": declarations}]
    if agent_dialect:
        # 后端把 Claude 族模型路由到另一条路径，
        # 并从标签而不是从 `model` 读取它是哪一种。
        is_claude = "claude" in call.model.lower()
        request["labels"] = {
            "used_claude": str(is_claude).lower(),
            "used_claude_conservative": str(is_claude).lower(),
        }
        request["sessionId"] = uuid.uuid4().hex
    return request


def _contents(messages: list[ChatMessage]) -> list[dict[str, object]]:
    """各回合（不含系统消息），使用 Gemini 接受的 role。

    ``tool`` 消息降级为用户回合。重建 Gemini 的
    ``functionResponse`` 需要它所回答的那次调用的 id，而
    :class:`ChatMessage` 只带一个 role 和一个字符串 —— 所以这是接口的
    限制，而不是疏漏。因此工具*结果*以纯文本到达模型；
    返回的*工具调用*则被如实读取。
    """
    turns: list[dict[str, object]] = []
    for message in messages:
        if message.role == "system" or not message.content:
            continue
        role = _ROLE_MAP.get(message.role, "user")
        turns.append({"role": role, "parts": [{"text": message.content}]})
    return turns


def _function_declarations(tools: list[dict[str, object]] | None) -> list[dict[str, object]]:
    """把 OpenAI 形状的工具定义映射为 Gemini 的 function declaration。"""
    if not tools:
        return []
    declarations: list[dict[str, object]] = []
    for tool in tools:
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        if not isinstance(fn, dict):
            continue
        name = fn.get("name")
        if not isinstance(name, str) or not name:
            continue
        declaration: dict[str, object] = {"name": name}
        description = fn.get("description")
        if isinstance(description, str) and description:
            declaration["description"] = description
        parameters = fn.get("parameters")
        if isinstance(parameters, dict):
            declaration["parameters"] = parameters
        declarations.append(declaration)
    return declarations


def read_candidate(body: dict[str, Any]) -> tuple[str, list[dict[str, object]], str]:
    """从单个响应体里取出 ``(text, tool_calls, finish_reason)``。"""
    candidates = body.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return "", [], "stop"
    first = candidates[0]
    if not isinstance(first, dict):
        return "", [], "stop"

    content = first.get("content")
    parts = content.get("parts") if isinstance(content, dict) else None
    texts: list[str] = []
    tool_calls: list[dict[str, object]] = []
    if isinstance(parts, list):
        for part in parts:
            if not isinstance(part, dict):
                continue
            text = part.get("text")
            if isinstance(text, str) and text:
                texts.append(text)
            fn = part.get("functionCall")
            if isinstance(fn, dict) and isinstance(fn.get("name"), str):
                tool_calls.append(
                    {
                        "id": fn.get("id") if isinstance(fn.get("id"), str) else "",
                        "name": fn["name"],
                        # Divine 其余部分期望参数是 JSON 字符串，
                        # 也就是 OpenAI 形状交付它们的方式。
                        "arguments": json.dumps(fn.get("args") or {}),
                    }
                )

    finish = first.get("finishReason")
    return (
        "".join(texts),
        tool_calls,
        finish.lower() if isinstance(finish, str) and finish else "stop",
    )


def _sse_payload(line: str) -> dict[str, Any] | None:
    """解析 SSE 流中的一行 ``data:``，其余一概忽略。"""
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
