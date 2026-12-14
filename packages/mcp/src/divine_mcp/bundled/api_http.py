"""内置 api-http-mcp 服务商（M1c Task 6）。

进程内 MCP 服务器，暴露由 ``httpx.AsyncClient`` 支撑的 ``http.*`` 工具。
它实现 :mod:`divine_mcp.bundled.in_process_runtime` 里的
:class:`BundledServer` 协议，后者把它适配到 SDK 的
:class:`mcp.server.Server`，于是通用的 :class:`divine_mcp.client.McpSession`
能在相连的内存流上与它对话，零子进程开销。

工具面（在 :mod:`divine_mcp.providers.builtin_specs` 中镜像）：

* ``http.request``           — 执行一次 HTTP 请求，返回结构化
  包络：``{status, headers, body_text, body_json, elapsed_ms, url}``。
* ``http.assert_status``     — 断言上一次响应的状态码。
* ``http.assert_json_path``  — 断言某个 JSONPath 表达式可解析，并
  （可选）等于 / 正则匹配期望值。
* ``http.assert_header``     — 断言响应头等于某值
  （头部名不区分大小写）。
* ``http.assert_pdf_text``   — 抽取 PDF 响应体的文本，并
  断言它包含给定子串 / 匹配某正则。

断言失败会抛 :class:`AssertionError`；SDK 的工具调用包装层
捕获它并发出 ``isError=true`` 的 MCP ``CallToolResult``，通用客户端
将其呈现为 :class:`McpToolFailed`。

该服务商在会话生命周期内持有单个共享的
:class:`httpx.AsyncClient`，首次 ``http.request`` 时惰性实例化，
会话拆除时由 :meth:`aclose` 释放。

"""

from __future__ import annotations

import base64
import io
import json
import re
from typing import TYPE_CHECKING, Any, cast

import httpx
from jsonpath_ng.ext import parse as jsonpath_parse
from mcp.types import TextContent, Tool
from pypdf import PdfReader

if TYPE_CHECKING:
    from divine_mcp.models import McpProviderConfig

_DEFAULT_TIMEOUT_SECONDS = 30.0


class ApiHttpServer:
    """内置 api-http-mcp 服务商的 ``BundledServer`` 实现。

    工具面见模块 docstring。实例由 :func:`build_api_http_server` 按
    进程内会话创建；并发进入同一会话的调用共享底层
    :class:`httpx.AsyncClient` 及其连接池。

    """

    def __init__(self, provider: McpProviderConfig) -> None:
        # ``provider`` 目前在运行时未被使用 —— http 工具是无状态的，
        # 所有旋钮（URL、headers、超时）都来自每次调用的参数。
        # 我们保留这个引用，好让将来的工作区级旋钮
        # （出口白名单、默认 headers、mTLS）能在不改变构建器
        # 签名的前提下接入。
        self._provider = provider
        self._client: httpx.AsyncClient | None = None

    # -- BundledServer 协议 ----------------------------------------------------

    async def list_tools(self) -> list[Tool]:
        return _tool_catalog()

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> list[TextContent]:
        if name == "http.request":
            return await self._do_request(arguments)
        if name == "http.assert_status":
            return _assert_status(arguments)
        if name == "http.assert_json_path":
            return _assert_json_path(arguments)
        if name == "http.assert_header":
            return _assert_header(arguments)
        if name == "http.assert_pdf_text":
            return _assert_pdf_text(arguments)
        raise ValueError(f"unknown tool {name!r}")

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # -- 内部实现 --------------------------------------------------------------

    async def _do_request(self, args: dict[str, Any]) -> list[TextContent]:
        method = str(args["method"]).upper()
        url = str(args["url"])
        timeout = float(cast("float", args.get("timeout_seconds", _DEFAULT_TIMEOUT_SECONDS)))
        follow_redirects = bool(args.get("follow_redirects", True))

        headers_obj = args.get("headers")
        headers: dict[str, str] | None
        if headers_obj is None:
            headers = None
        else:
            headers = {str(k): str(v) for k, v in dict(headers_obj).items()}

        json_body = args.get("json")
        raw_body = args.get("body")
        content: str | bytes | None
        if raw_body is None:
            content = None
        elif isinstance(raw_body, str | bytes):
            content = raw_body
        else:
            content = str(raw_body)

        # 每次请求一个 client：让超时/follow_redirects 在每次调用
        # 都生效，且不把状态泄漏到无关调用之间。连接池
        # 开销对执行器的调用频率可以忽略，语义也
        # 更容易推理。
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=follow_redirects) as client:
            response = await client.request(
                method,
                url,
                headers=headers,
                json=json_body,
                content=content,
            )

        try:
            body_json: Any = response.json()
        except ValueError:
            # 当响应体不是 JSON 时，httpx 会抛 json.JSONDecodeError
            # （ValueError 的子类）。按 ValueError 捕获，于是内置
            # 服务商对该层级的任一分支都保持健壮。
            body_json = None

        payload: dict[str, Any] = {
            "status": response.status_code,
            "headers": dict(response.headers),
            "body_text": response.text,
            "body_json": body_json,
            "elapsed_ms": int(response.elapsed.total_seconds() * 1000),
            "url": str(response.url),
        }
        if _is_binary(response.headers.get("content-type", "")):
            # 对二进制载荷（PDF、图片）而言 ``body_text`` 是乱码。
            # 同时携带原始字节，好让下游断言能解析它们。
            payload["body_base64"] = base64.b64encode(response.content).decode("ascii")
        return [TextContent(type="text", text=json.dumps(payload))]


def build_api_http_server(provider: McpProviderConfig) -> ApiHttpServer:
    """匹配 ``BundledBuilder`` 可调用签名的工厂。"""
    return ApiHttpServer(provider)


# ---------------------------------------------------------------------------
# 工具目录 & 无状态断言。
# ---------------------------------------------------------------------------


def _tool_catalog() -> list[Tool]:
    return [
        Tool(
            name="http.request",
            description="Execute an HTTP request via httpx.AsyncClient.",
            input_schema={
                "type": "object",
                "required": ["method", "url"],
                "properties": {
                    "method": {"type": "string"},
                    "url": {"type": "string"},
                    "headers": {"type": "object"},
                    "json": {"type": "object"},
                    "body": {"type": "string"},
                    "timeout_seconds": {"type": "number"},
                    "follow_redirects": {"type": "boolean"},
                },
            },
        ),
        Tool(
            name="http.assert_status",
            description="Assert a response status code equals an expected integer.",
            input_schema={
                "type": "object",
                "required": ["result", "equals"],
                "properties": {
                    "result": {"type": "object"},
                    "equals": {"type": "integer"},
                },
            },
        ),
        Tool(
            name="http.assert_json_path",
            description=(
                "Assert a JSONPath expression resolves on the response body and "
                "optionally equals / matches an expected value."
            ),
            input_schema={
                "type": "object",
                "required": ["result", "path"],
                "properties": {
                    "result": {"type": "object"},
                    "path": {"type": "string"},
                    "equals": {},
                    "matches": {"type": "string"},
                },
            },
        ),
        Tool(
            name="http.assert_pdf_text",
            description=(
                "Extract text from a PDF response body and assert it contains "
                "every given substring and/or matches a regular expression."
            ),
            input_schema={
                "type": "object",
                "required": ["result"],
                "properties": {
                    "result": {"type": "object"},
                    "contains": {"type": "array", "items": {"type": "string"}},
                    "matches": {"type": "string"},
                    "page": {"type": "integer", "description": "1-based page; default all"},
                },
            },
        ),
        Tool(
            name="http.assert_header",
            description=(
                "Assert a response header equals an expected value "
                "(header name match is case-insensitive)."
            ),
            input_schema={
                "type": "object",
                "required": ["result", "name", "equals"],
                "properties": {
                    "result": {"type": "object"},
                    "name": {"type": "string"},
                    "equals": {"type": "string"},
                },
            },
        ),
    ]


def _assert_status(args: dict[str, Any]) -> list[TextContent]:
    result = _require_result(args)
    actual = int(result["status"])
    expected = int(args["equals"])
    if actual != expected:
        raise AssertionError(f"status {actual} != {expected}")
    return [TextContent(type="text", text="ok")]


def _assert_json_path(args: dict[str, Any]) -> list[TextContent]:
    result = _require_result(args)
    body = result.get("body_json")
    if body is None:
        raise AssertionError("body is not JSON")
    path = str(args["path"])
    matches = [m.value for m in jsonpath_parse(path).find(body)]
    if not matches:
        raise AssertionError(f"jsonpath {path} produced no match")
    actual = matches[0]
    if "equals" in args and actual != args["equals"]:
        raise AssertionError(f"jsonpath {path}: {actual!r} != {args['equals']!r}")
    if "matches" in args:
        pattern = str(args["matches"])
        if re.match(pattern, str(actual)) is None:
            raise AssertionError(f"jsonpath {path}: {actual!r} !~ /{pattern}/")
    return [TextContent(type="text", text=json.dumps({"matched": actual}))]


def _assert_header(args: dict[str, Any]) -> list[TextContent]:
    result = _require_result(args)
    headers_raw = result.get("headers", {})
    if not isinstance(headers_raw, dict):
        raise AssertionError("response headers missing or malformed")
    target = str(args["name"]).lower()
    found: str | None = None
    for key, value in headers_raw.items():
        if str(key).lower() == target:
            found = str(value)
            break
    expected = str(args["equals"])
    if found != expected:
        raise AssertionError(f"header {args['name']}: {found!r} != {expected!r}")
    return [TextContent(type="text", text="ok")]


def _require_result(args: dict[str, Any]) -> dict[str, Any]:
    """把 ``result`` 参数强制转成 dict，否则抛 ``AssertionError``。

    针对上一次响应做断言的工具接受 ``http.request`` 产出的结构化
    包络。忘记传它的调用方（或传了字符串化的 JSON）会得到
    清晰的错误，而不是调用深处一个不透明的 ``KeyError``。

    """
    raw = args.get("result")
    if isinstance(raw, dict):
        return cast("dict[str, Any]", raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"`result` is not valid JSON: {exc}") from exc
        if isinstance(parsed, dict):
            return cast("dict[str, Any]", parsed)
    raise AssertionError("`result` must be the http.request response envelope")


def _is_binary(content_type: str) -> bool:
    ct = content_type.split(";")[0].strip().lower()
    return bool(ct) and not (
        ct.startswith("text/")
        or ct.endswith(("json", "xml", "javascript", "x-www-form-urlencoded"))
    )


def _pdf_text(result: dict[str, Any], page: int | None) -> str:
    encoded = result.get("body_base64")
    if not isinstance(encoded, str):
        raise AssertionError("response has no binary body — did the endpoint return a PDF?")
    pages = PdfReader(io.BytesIO(base64.b64decode(encoded))).pages
    if page is None:
        return "\n".join(p.extract_text() or "" for p in pages)
    if not 1 <= page <= len(pages):
        raise AssertionError(f"page {page} out of range (PDF has {len(pages)} pages)")
    return pages[page - 1].extract_text() or ""


def _assert_pdf_text(args: dict[str, Any]) -> list[TextContent]:
    """断言抽取出的 PDF 文本包含给定子串 / 匹配某正则。

    在 ``contains`` 检查之前先规整空白：PDF 抽取会按版式
    断行，于是对一句人类写的短语做字面比较会因与文档
    对错毫无关系的原因而失败。

    """
    result = _require_result(args)
    page = args.get("page")
    text = _pdf_text(result, int(page) if page is not None else None)
    normalized = " ".join(text.split())
    for needle in args.get("contains", []):
        if " ".join(str(needle).split()) not in normalized:
            raise AssertionError(f"pdf text does not contain {needle!r}")
    if "matches" in args:
        pattern = str(args["matches"])
        if re.search(pattern, text) is None:
            raise AssertionError(f"pdf text does not match /{pattern}/")
    return [TextContent(type="text", text=json.dumps({"chars": len(text)}))]
