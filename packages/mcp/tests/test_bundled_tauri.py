"""内置 tauri-mcp 服务商 —— 无需 Tauri 应用的契约检查。

驱动真实应用由桌面套件覆盖；这里关心的是：该服务商已接入内置
注册表、通告的工具目录与其内置规格承诺的完全一致、在尚未启动
任何东西之前运行步骤时给出可理解的失败，以及
对桩正确使用 W3C WebDriver 协议。

"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from divine_mcp.bundled.in_process_runtime import get_bundled_builder
from divine_mcp.bundled.tauri import (
    PROVIDER_NAME,
    TauriServer,
    build_tauri_server,
)
from divine_mcp.models import McpProviderConfig, McpTransport
from divine_mcp.providers.builtin_specs import BUILTIN_SPECS

_ELEMENT_KEY = "element-6066-11e4-a52e-4f735466cecf"


def _config() -> McpProviderConfig:
    return McpProviderConfig(
        id="builtin:tauri-mcp",
        workspace_id="_builtin_",
        name=PROVIDER_NAME,
        kind="desktop",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://tauri",
    )


def test_provider_resolves_through_the_bundled_registry() -> None:
    """惰性导入入口让运行时能找到我们，而无需让
    bundled 包急切导入每个服务商。"""
    assert get_bundled_builder(PROVIDER_NAME) is not None


@pytest.mark.asyncio
async def test_tool_catalog_matches_the_builtin_spec() -> None:
    """通告的工具与规格的 `config_json` 不得漂移 ——
    路由与文档都是以规格为准写的。"""
    spec = next(s for s in BUILTIN_SPECS if s.name == PROVIDER_NAME)
    advertised = {t.name for t in await build_tauri_server(_config()).list_tools()}
    assert advertised == set(spec.config_json["tools"])


@pytest.mark.asyncio
async def test_tools_before_launch_say_so() -> None:
    """忘了 `tauri.launch` 的步骤应当点名缺失的那一步，
    而不是在 HTTP 客户端深处失败。"""
    server = build_tauri_server(_config())
    with pytest.raises(AssertionError, match=r"tauri\.launch"):
        await server.call_tool("tauri.click", {"css": ".add-btn"})


@pytest.mark.asyncio
async def test_missing_selector_is_reported_as_such() -> None:
    server = _attached(_FakeDriver())
    with pytest.raises(AssertionError, match="a selector is required"):
        await server.call_tool("tauri.click", {})


@pytest.mark.asyncio
async def test_unknown_tool_is_named() -> None:
    server = build_tauri_server(_config())
    with pytest.raises(AssertionError, match=r"unknown tool: tauri\.levitate"):
        await server.call_tool("tauri.levitate", {})


# ---------------------------------------------------------------------------
# WebDriver 协议行为，对一个桩传输。
# ---------------------------------------------------------------------------


class _FakeDriver:
    """该服务商所讲的那部分 W3C WebDriver。

    像内嵌服务器那样应答 —— 包括把失败报在 body 而不是状态行
    里，而这正是天真客户端会搞错的
    情形。

    """

    def __init__(self, *, text: str = "新备注", displayed: bool = True) -> None:
        self.text = text
        self.displayed = displayed
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        #: 应当能解析的选择器；其他一律回 "no such element"。
        self.known = {".note-title", ".add-btn", ".search", ".error-bar"}
        self.missing: set[str] = set()

    async def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body: dict[str, Any] = {}
        if request.content:
            body = json.loads(request.content)
        self.calls.append((request.method, path, body))

        if path == "/status":
            return httpx.Response(200, json={"value": {"ready": True}})
        if path == "/session" and request.method == "POST":
            return httpx.Response(200, json={"value": {"sessionId": "s-1"}})
        if path.endswith("/element") and request.method == "POST":
            value = str(body.get("value", ""))
            if value in self.known and value not in self.missing:
                return httpx.Response(200, json={"value": {_ELEMENT_KEY: "e-1"}})
            return httpx.Response(
                404,
                json={"value": {"error": "no such element", "message": "Unable to locate element"}},
            )
        if path.endswith("/text"):
            return httpx.Response(200, json={"value": self.text})
        if path.endswith("/displayed"):
            return httpx.Response(200, json={"value": self.displayed})
        if path.endswith("/screenshot"):
            return httpx.Response(200, json={"value": "iVBORw0KGgo="})
        if path.endswith("/execute/sync"):
            return httpx.Response(200, json={"value": ["Rapat/2026-08-28/meet-abc-1400.md"]})
        return httpx.Response(200, json={"value": None})


def _attached(driver: _FakeDriver) -> TauriServer:
    """一个已经对着桩「启动」过的服务器，没有进程需要持有。"""
    server = build_tauri_server(_config())
    server._client = httpx.AsyncClient(transport=httpx.MockTransport(driver.handler))
    server._session_id = "s-1"
    return server


@pytest.mark.asyncio
async def test_click_resolves_the_element_then_clicks_it() -> None:
    driver = _FakeDriver()
    server = _attached(driver)
    await server.call_tool("tauri.click", {"css": ".add-btn"})
    paths = [path for _, path, _ in driver.calls]
    assert paths == ["/session/s-1/element", "/session/s-1/element/e-1/click"]


@pytest.mark.asyncio
async def test_type_text_clears_first_only_when_asked() -> None:
    driver = _FakeDriver()
    server = _attached(driver)
    await server.call_tool("tauri.type_text", {"css": ".search", "text": "a"})
    assert not any(path.endswith("/clear") for _, path, _ in driver.calls)

    driver.calls.clear()
    await server.call_tool("tauri.type_text", {"css": ".search", "text": "a", "clear": True})
    assert any(path.endswith("/clear") for _, path, _ in driver.calls)


@pytest.mark.asyncio
async def test_assert_text_contains_and_equals() -> None:
    server = _attached(_FakeDriver(text="Gate review"))
    await server.call_tool("tauri.assert_text", {"css": ".note-title", "contains": "Gate"})
    await server.call_tool("tauri.assert_text", {"css": ".note-title", "equals": "Gate review"})
    with pytest.raises(AssertionError, match="does not contain"):
        await server.call_tool("tauri.assert_text", {"css": ".note-title", "contains": "Retro"})


@pytest.mark.asyncio
async def test_assert_text_without_a_comparison_says_so() -> None:
    server = _attached(_FakeDriver())
    with pytest.raises(AssertionError, match="needs `equals` or `contains`"):
        await server.call_tool("tauri.assert_text", {"css": ".note-title"})


@pytest.mark.asyncio
async def test_assert_visible_absent_passes_when_nothing_matches() -> None:
    """ "这不该出现在屏幕上"和它的反面一样常见 ——
    比如一条本不该出现的错误条。"""
    driver = _FakeDriver()
    driver.missing = {".error-bar"}
    server = _attached(driver)
    await server.call_tool("tauri.assert_visible", {"css": ".error-bar", "absent": True})


@pytest.mark.asyncio
async def test_assert_visible_absent_fails_when_the_element_is_there() -> None:
    server = _attached(_FakeDriver(displayed=True))
    with pytest.raises(AssertionError, match="expected absent"):
        await server.call_tool("tauri.assert_visible", {"css": ".error-bar", "absent": True})


@pytest.mark.asyncio
async def test_a_missing_element_names_the_selector() -> None:
    driver = _FakeDriver()
    server = _attached(driver)
    with pytest.raises(AssertionError, match=r"no element matched css selector '\.nope'"):
        await server.call_tool("tauri.click", {"css": ".nope", "timeout_seconds": 0.1})


@pytest.mark.asyncio
async def test_eval_returns_the_scripts_value() -> None:
    """通向 Rust 的接缝：步骤断言后端做了什么，而不只是
    DOM 显示了什么。"""
    server = _attached(_FakeDriver())
    blocks = await server.call_tool(
        "tauri.eval",
        {"script": "return window.__TAURI_INTERNALS__.invoke('list_vault')"},
    )
    assert json.loads(blocks[0].text) == ["Rapat/2026-08-28/meet-abc-1400.md"]  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_screenshot_comes_back_as_an_image_block() -> None:
    """runner 会把图片块变成 SCREENSHOT 产物；
    文本块则只会变成一坨不可读的内容。"""
    server = _attached(_FakeDriver())
    blocks = await server.call_tool("tauri.screenshot", {})
    assert blocks[0].type == "image"
    # 该字段是别名的：构造时用 `mimeType`，读取时用 `mime_type`
    assert blocks[0].mime_type == "image/png"  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_launch_refuses_a_port_someone_else_is_serving() -> None:
    """接上一个陌生进程的窗口比失败更糟：被拉起的
    进程永远不会绑定，没人会注意到，之后每个步骤都在驱动错误的
    应用。

    这里用真实监听器而不是模拟传输，因为 launch 会自建
    客户端并丢弃这里注入的那一个 —— 那正是这项检查
    可能什么都没测却显示通过的原因。

    """

    async def serve(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        body = b'{"value":{"ready":true}}'
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()

    listener = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = listener.sockets[0].getsockname()[1]
    try:
        server = build_tauri_server(_config())
        with pytest.raises(AssertionError, match="already serving WebDriver"):
            await server.call_tool(
                "tauri.launch",
                {"command": ["/usr/bin/true"], "port": port, "timeout_seconds": 1},
            )
    finally:
        listener.close()
        await listener.wait_closed()


@pytest.mark.asyncio
async def test_stop_video_without_start_says_so() -> None:
    server = _attached(_FakeDriver())
    with pytest.raises(AssertionError, match=r"call `tauri\.start_video` first"):
        await server.call_tool("tauri.stop_video", {})


@pytest.mark.asyncio
async def test_launch_without_a_server_explains_the_likely_cause() -> None:
    """最常见的原因是应用构建时没带该插件，所以要说出来，
    而不是留下一个裸的连接错误。"""
    server = build_tauri_server(_config())
    with pytest.raises(AssertionError, match="wdio plugin"):
        await server.call_tool("tauri.launch", {"port": 1, "timeout_seconds": 0.3})
