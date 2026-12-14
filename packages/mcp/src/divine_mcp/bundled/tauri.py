"""内置 tauri-mcp 服务商 —— 面向 Tauri 2 应用的桌面端测试。

与 :mod:`divine_mcp.bundled.slint` 一样，这是**桥接层，而非驱动器**：它
接管应用进程，并把 Divine 稳定的 ``tauri.*`` 步骤契约
转译到应用本来就会说的事情上。与 Slint 不同，那件事
不是自定义协议 —— 而是 **W3C WebDriver**，由应用内的
`tauri-plugin-wdio-webdriver` 提供。由此有两点值得了解：

* 它在 macOS 上可用。独立的 ``tauri-driver`` 二进制驱动
  平台原生 WebDriver，且只存在于 Windows 与 Linux；进程内服务器
  完全绕开了这一点，官方 ``@wdio/tauri-service`` 也因此在 macOS 上可用。
  * 这里没有一处是 Companion 专属的。任何注册了该插件的 Tauri 应用
都能被本服务商驱动，应用自身代码也不必知道
  自己正被测。

所以被测应用必须以注册该插件的方式构建 —— 与 Slint 相同的
交易，那里应用必须嵌入 MCP 服务器。推荐的形状是
用一个 cargo feature，好让 release 构建不带服务器::

[features]
    wdio = ["dep:tauri-plugin-wdio-webdriver"]

#[cfg(feature = "wdio")]
    let builder = builder.plugin(tauri_plugin_wdio_webdriver::init());

工具面（与 :mod:`divine_mcp.providers.builtin_specs` 保持同步）：

* ``tauri.launch``          —— 拉起二进制，等待 WebDriver 服务器，
打开会话。
  * ``tauri.close``           —— 结束会话并停止进程。
* ``tauri.click``           —— 点击第一个匹配选择器的元素。
* ``tauri.type_text``       —— 向元素发送文本。
* ``tauri.get_text``        —— 读取元素渲染出来的文本。
* ``tauri.assert_text``     —— 断言元素文本包含 / 等于某串。
* ``tauri.assert_visible``  —— 断言元素存在且已显示。
* ``tauri.eval``            —— 在 webview 中执行 JavaScript 并返回其
值。这是通往 Rust 侧的接缝：页面自己的
  ``window.__TAURI_INTERNALS__.invoke`` 能调到真实命令，于是步骤可以
  断言后端实际做了什么，而不只是断言 DOM。
  * ``tauri.screenshot``      —— 窗口的 PNG，以 image 块返回，
于是 runner 把它归档为 SCREENSHOT 产物。

断言失败会抛 :class:`AssertionError`；SDK 的工具调用包装层
把它们变成 MCP 错误结果，通用客户端再呈现为
:class:`divine_mcp.client.McpToolFailed`。


"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import time
from typing import TYPE_CHECKING, Any, cast

import httpx
from mcp.types import (
    BlobResourceContents,
    EmbeddedResource,
    ImageContent,
    TextContent,
    Tool,
)

from divine_mcp.bundled._video import VIDEO_INTERVAL_MS, VIDEO_MAX_FRAMES, encode_video
from divine_mcp.bundled.in_process_runtime import register_bundled_builder

if TYPE_CHECKING:
    from divine_mcp.models import McpProviderConfig

PROVIDER_NAME = "tauri-mcp"

_HOST = "127.0.0.1"
#: `tauri-plugin-wdio-webdriver` 的默认端口；与插件自身的
#: 默认值一致，于是普通应用构建无需额外配置。
_DEFAULT_PORT = 4445
_DEFAULT_LAUNCH_TIMEOUT = 60.0
_DEFAULT_CALL_TIMEOUT = 30.0
#: W3C WebDriver 响应用来携带元素引用的那个键。
_ELEMENT_KEY = "element-6066-11e4-a52e-4f735466cecf"


class TauriServer:
    """内置 tauri-mcp 服务商的 ``BundledServer`` 实现。

    每个进程内会话一个实例。它最多持有一个应用进程
    与一个 WebDriver 会话；第二次 ``tauri.launch`` 会替换
    第一个，而拆除时总会把两者都停掉。

    """

    def __init__(self, provider: McpProviderConfig) -> None:
        self._provider = provider
        self._proc: asyncio.subprocess.Process | None = None
        self._client: httpx.AsyncClient | None = None
        self._session_id: str | None = None
        self._base: str = f"http://{_HOST}:{_DEFAULT_PORT}"
        #: 当 launch 拉起了进程时置位，于是 close 只杀自己启动的东西。
        self._owns_process = False
        #: 屏幕录制：按定时器采样帧，停止时编码。
        self._video_frames: list[bytes] = []
        self._video_task: asyncio.Task[None] | None = None
        self._video_interval_ms = VIDEO_INTERVAL_MS
        self._filming = False

    # -- BundledServer 协议 ------------------------------------------------

    async def list_tools(self) -> list[Tool]:
        return _tool_catalog()

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> list[TextContent | ImageContent | EmbeddedResource]:
        if name == "tauri.launch":
            return [TextContent(type="text", text=await self._launch(arguments))]
        if name == "tauri.close":
            await self._stop()
            return [TextContent(type="text", text="application stopped")]
        if name == "tauri.screenshot":
            return [
                ImageContent(
                    type="image",
                    data=await self._screenshot(),
                    mimeType="image/png",
                )
            ]
        if name == "tauri.click":
            await self._click(arguments)
            return [TextContent(type="text", text="ok")]
        if name == "tauri.type_text":
            await self._type_text(arguments)
            return [TextContent(type="text", text="ok")]
        if name == "tauri.get_text":
            return [TextContent(type="text", text=await self._text_of(arguments))]
        if name == "tauri.assert_text":
            return [TextContent(type="text", text=await self._assert_text(arguments))]
        if name == "tauri.assert_visible":
            return [TextContent(type="text", text=await self._assert_visible(arguments))]
        if name == "tauri.start_video":
            return self._start_video(arguments)
        if name == "tauri.stop_video":
            return await self._stop_video()
        if name == "tauri.eval":
            return [TextContent(type="text", text=json.dumps(await self._eval(arguments)))]
        raise AssertionError(f"unknown tool: {name}")

    async def aclose(self) -> None:
        await self._stop()

    # -- 生命周期 ---------------------------------------------------------

    async def _launch(self, arguments: dict[str, Any]) -> str:
        """启动应用（若已有在跑的则跳过）并打开一个会话。

        ``command`` 是可选的：一套测试可以让服务商指向一个
        已在运行的应用 —— 例如本地开发时的 ``tauri dev`` 会话 ——
        只给 ``port`` 即可。

        """
        await self._stop()

        port = int(arguments.get("port") or _DEFAULT_PORT)
        self._base = f"http://{_HOST}:{port}"
        timeout = float(arguments.get("timeout_seconds") or _DEFAULT_LAUNCH_TIMEOUT)
        self._client = httpx.AsyncClient(timeout=_DEFAULT_CALL_TIMEOUT)

        command = _command_of(arguments)
        if command:
            # 端口上已有别的东西应答时，拒绝再拉起。
            # 没有这一步，下面的轮询会对陌生进程成功，
            # 我们拉起的进程绑定失败却无人察觉，之后每个
            # 步骤都在驱动别人的窗口 —— 一个崩溃的用例正是
            # 这样悄悄毒化它后面的用例。
            # 前一个用例的应用可能还在释放 socket，所以
            # 判定它是「别人的」之前先等一会儿。
            if not await self._port_free(grace_seconds=5.0):
                raise AssertionError(
                    f"something is already serving WebDriver on {self._base}. "
                    "Stop it first, or omit `command` to attach to it on purpose."
                )
            env = {
                **os.environ,
                **self._provider.env,
                **{str(k): str(v) for k, v in (arguments.get("env") or {}).items()},
            }
            self._proc = await asyncio.create_subprocess_exec(
                *command,
                env=env,
                cwd=arguments.get("cwd") or None,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._owns_process = True

        await self._await_ready(timeout)
        self._session_id = await self._open_session()
        return f"session {self._session_id} on {self._base}"

    async def _port_free(self, *, grace_seconds: float) -> bool:
        """目标端口上再无任何 WebDriver 应答时为真。"""
        deadline = time.monotonic() + grace_seconds
        while True:
            try:
                response = await self._http().get(f"{self._base}/status", timeout=2.0)
                answered = response.status_code == httpx.codes.OK
            except httpx.HTTPError:
                return True
            if not answered:
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.25)

    async def _await_ready(self, budget_seconds: float) -> None:
        """轮询 ``GET /status`` 直到嵌入服务器应答。

        Tauri 应用必须先建好窗口并启动插件的监听器，
        然后才能提供任何服务，而冷启动时这并非瞬间完成。
        轮询胜过固定 sleep —— 后者要么 flaky 要么慢。

        """
        deadline = time.monotonic() + budget_seconds
        last: str = "no attempt made"
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.returncode is not None:
                raise AssertionError(
                    f"the application exited with code {self._proc.returncode} before "
                    f"its WebDriver server answered on {self._base}"
                )
            try:
                response = await self._http().get(f"{self._base}/status")
                if response.status_code == httpx.codes.OK:
                    return
                last = f"HTTP {response.status_code}"
            except httpx.HTTPError as exc:
                last = str(exc)
            await asyncio.sleep(0.25)
        raise AssertionError(
            f"no WebDriver server on {self._base} after {budget_seconds:g}s ({last}). "
            "Is the app built with the wdio plugin registered?"
        )

    async def _open_session(self) -> str:
        payload = await self._post("/session", {"capabilities": {"alwaysMatch": {}}})
        value = payload.get("value") or {}
        session_id = value.get("sessionId") or payload.get("sessionId")
        if not isinstance(session_id, str):
            raise AssertionError(f"WebDriver did not return a session id: {payload!r}")
        return session_id

    async def _stop(self) -> None:
        await self._stop_sampling()
        if self._session_id is not None and self._client is not None:
            # 尽力而为：应用可能已经不在了，而关闭会话失败
            # 不得掩盖真正结束测试的那件事。
            with contextlib.suppress(httpx.HTTPError):
                await self._client.delete(f"{self._base}/session/{self._session_id}")
            self._session_id = None
        if self._proc is not None and self._owns_process:
            if self._proc.returncode is None:
                self._proc.terminate()
                with contextlib.suppress(TimeoutError, asyncio.TimeoutError):
                    await asyncio.wait_for(self._proc.wait(), timeout=5)
                if self._proc.returncode is None:
                    self._proc.kill()
                    await self._proc.wait()
            self._proc = None
            self._owns_process = False
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # -- WebDriver 管道 ----------------------------------------------------

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            raise AssertionError("call tauri.launch before any other tauri.* tool")
        return self._client

    def _session(self) -> str:
        if self._session_id is None:
            raise AssertionError("call tauri.launch before any other tauri.* tool")
        return self._session_id

    async def _post(
        self, path: str, body: dict[str, Any], *, allow_error: bool = False
    ) -> dict[str, Any]:
        response = await self._http().post(f"{self._base}{path}", json=body)
        return _unwrap(response, path, allow_error=allow_error)

    async def _get(self, path: str) -> dict[str, Any]:
        response = await self._http().get(f"{self._base}{path}")
        return _unwrap(response, path)

    async def _find(self, arguments: dict[str, Any]) -> str:
        """把选择器解析成元素引用，反复重试直到它出现。

        React 应用在窗口起来之后才渲染，所以第一次查看会输掉
        一个测试并不想参与的竞态。在服务商内部重试，把这个
        时序细节挡在每个使用它的测试集之外。

        """
        using, value = _selector_of(arguments)
        timeout = float(arguments.get("timeout_seconds") or 5.0)
        deadline = time.monotonic() + timeout
        while True:
            payload = await self._post(
                f"/session/{self._session()}/element",
                {"using": using, "value": value},
                allow_error=True,
            )
            element = (payload.get("value") or {}).get(_ELEMENT_KEY)
            if isinstance(element, str):
                return element
            if time.monotonic() >= deadline:
                raise AssertionError(f"no element matched {using} {value!r} within {timeout:g}s")
            await asyncio.sleep(0.15)

    # -- 工具 ---------------------------------------------------------------

    async def _click(self, arguments: dict[str, Any]) -> None:
        element = await self._find(arguments)
        await self._post(f"/session/{self._session()}/element/{element}/click", {})

    async def _type_text(self, arguments: dict[str, Any]) -> None:
        element = await self._find(arguments)
        text = str(arguments.get("text", ""))
        if arguments.get("clear", False):
            await self._post(f"/session/{self._session()}/element/{element}/clear", {})
        await self._post(
            f"/session/{self._session()}/element/{element}/value",
            {"text": text},
        )

    async def _text_of(self, arguments: dict[str, Any]) -> str:
        element = await self._find(arguments)
        payload = await self._get(f"/session/{self._session()}/element/{element}/text")
        return str(payload.get("value", ""))

    async def _assert_text(self, arguments: dict[str, Any]) -> str:
        actual = await self._text_of(arguments)
        if "equals" in arguments:
            expected = str(arguments["equals"])
            if actual != expected:
                raise AssertionError(f"text {actual!r} != {expected!r}")
        elif "contains" in arguments:
            needle = str(arguments["contains"])
            if needle not in actual:
                raise AssertionError(f"text {actual!r} does not contain {needle!r}")
        else:
            raise AssertionError("tauri.assert_text needs `equals` or `contains`")
        return "ok"

    async def _assert_visible(self, arguments: dict[str, Any]) -> str:
        """断言元素已显示（给 ``absent`` 时断言未显示）。

        否定情形做成独立参数而不是第二个工具，因为
        「这个不该出现在屏幕上」与肯定情形一样常见 ——
        比如一条本不该出现的错误条。

        """
        absent = bool(arguments.get("absent", False))
        try:
            element = await self._find(arguments)
        except AssertionError:
            if absent:
                return "ok"
            raise
        payload = await self._get(f"/session/{self._session()}/element/{element}/displayed")
        displayed = bool(payload.get("value", False))
        if absent and displayed:
            using, value = _selector_of(arguments)
            raise AssertionError(f"{using} {value!r} is displayed but was expected absent")
        if not absent and not displayed:
            using, value = _selector_of(arguments)
            raise AssertionError(f"{using} {value!r} exists but is not displayed")
        return "ok"

    async def _eval(self, arguments: dict[str, Any]) -> Any:
        script = str(arguments["script"])
        args = list(arguments.get("args") or [])
        payload = await self._post(
            f"/session/{self._session()}/execute/sync",
            {"script": script, "args": args},
        )
        return payload.get("value")

    async def _screenshot(self) -> str:
        payload = await self._get(f"/session/{self._session()}/screenshot")
        return str(payload.get("value", ""))

    # -- 屏幕录制 ----------------------------------------------------------

    def _start_video(
        self, arguments: dict[str, Any]
    ) -> list[TextContent | ImageContent | EmbeddedResource]:
        """开始对窗口采样。

        录制是「报告说某个用例通过了」与「报告展示应用做了什么」
        之间的差别 —— 当失败是「有那么一瞬间出现了错误的界面」
        时，这份记录很值得拥有。

        """
        if self._filming:
            raise AssertionError("already filming — call `tauri.stop_video` first")
        raw = arguments.get("interval_ms", VIDEO_INTERVAL_MS)
        self._video_interval_ms = (
            int(raw) if isinstance(raw, int) and raw > 0 else VIDEO_INTERVAL_MS
        )
        self._video_frames = []
        self._session()  # 在这里失败，而不是在采样器里
        self._filming = True
        self._video_task = asyncio.create_task(self._sample_frames())
        return [TextContent(type="text", text=f"filming every {self._video_interval_ms}ms")]

    async def _sample_frames(self) -> None:
        """按定时器对窗口截图，直到被取消。"""
        while True:
            try:
                data = await self._screenshot()
            except Exception:  # 丢给繁忙 UI 的一帧不该终止录制
                data = ""
            if data:
                with contextlib.suppress(ValueError, TypeError):
                    self._video_frames.append(base64.b64decode(data, validate=False))
            if len(self._video_frames) >= VIDEO_MAX_FRAMES:
                return
            await asyncio.sleep(self._video_interval_ms / 1000)

    async def _stop_sampling(self) -> None:
        # 自行结束的采样器不得被读成「从未启动」。
        self._filming = False
        task, self._video_task = self._video_task, None
        if task is None:
            return
        task.cancel()
        # 拆除时不得抛错：已取消的采样器仍然必须
        # 让会话可关闭。
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    async def _stop_video(self) -> list[TextContent | ImageContent | EmbeddedResource]:
        if not self._filming:
            raise AssertionError("not filming — call `tauri.start_video` first")
        await self._stop_sampling()
        frames, self._video_frames = self._video_frames, []
        if not frames:
            raise AssertionError("no frames were captured")
        video = await asyncio.to_thread(
            encode_video, frames, self._video_interval_ms, tool="tauri.stop_video"
        )
        return [
            TextContent(type="text", text=f"captured {len(frames)} frame(s)"),
            EmbeddedResource(
                type="resource",
                resource=BlobResourceContents(
                    uri="tauri://window/recording.mp4",
                    mimeType="video/mp4",
                    blob=base64.b64encode(video).decode(),
                ),
            ),
        ]


def _command_of(arguments: dict[str, Any]) -> list[str]:
    raw = arguments.get("command")
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw]
    return [str(part) for part in cast("list[Any]", raw)]


def _selector_of(arguments: dict[str, Any]) -> tuple[str, str]:
    """步骤所寻址的元素，表示为 W3C ``(using, value)`` 对。"""
    if "css" in arguments:
        return "css selector", str(arguments["css"])
    if "xpath" in arguments:
        return "xpath", str(arguments["xpath"])
    if "selector" in arguments:
        return "css selector", str(arguments["selector"])
    raise AssertionError("a selector is required: pass `css`, `xpath`, or `selector`")


def _unwrap(response: httpx.Response, path: str, *, allow_error: bool = False) -> dict[str, Any]:
    """把 WebDriver 响应转成载荷 dict，或抛出其错误。

    WebDriver 把失败报在响应体里，而不只是状态行，
    所以漏读的错误之后会变成一个令人困惑的缺键。

    """
    try:
        payload = cast("dict[str, Any]", response.json())
    except ValueError as exc:
        raise AssertionError(f"{path}: WebDriver returned non-JSON: {response.text[:200]}") from exc
    value = payload.get("value")
    if isinstance(value, dict) and "error" in value and not allow_error:
        message = value.get("message") or value["error"]
        raise AssertionError(f"{path}: {value['error']}: {message}")
    return payload


def build_tauri_server(provider: McpProviderConfig) -> TauriServer:
    """与 ``BundledBuilder`` 可调用签名匹配的工厂。"""
    return TauriServer(provider)


def _tool_catalog() -> list[Tool]:
    selector_props: dict[str, Any] = {
        "css": {"type": "string"},
        "xpath": {"type": "string"},
        "selector": {"type": "string"},
        "timeout_seconds": {"type": "number"},
    }
    return [
        Tool(
            name="tauri.launch",
            description=(
                "Start a Tauri application and open a WebDriver session against its "
                "embedded server. Omit `command` to attach to an app already running."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": ["string", "array"], "items": {"type": "string"}},
                    "cwd": {"type": "string"},
                    "env": {"type": "object"},
                    "port": {"type": "integer"},
                    "timeout_seconds": {"type": "number"},
                },
            },
        ),
        Tool(
            name="tauri.close",
            description="End the WebDriver session and stop the application.",
            input_schema={"type": "object", "properties": {}},
        ),
        Tool(
            name="tauri.click",
            description="Click the first element matching the selector.",
            input_schema={"type": "object", "properties": selector_props},
        ),
        Tool(
            name="tauri.type_text",
            description="Send text to the element matching the selector.",
            input_schema={
                "type": "object",
                "required": ["text"],
                "properties": {
                    **selector_props,
                    "text": {"type": "string"},
                    "clear": {"type": "boolean"},
                },
            },
        ),
        Tool(
            name="tauri.get_text",
            description="Return the rendered text of the matching element.",
            input_schema={"type": "object", "properties": selector_props},
        ),
        Tool(
            name="tauri.assert_text",
            description="Assert the matching element's text equals or contains a value.",
            input_schema={
                "type": "object",
                "properties": {
                    **selector_props,
                    "equals": {"type": "string"},
                    "contains": {"type": "string"},
                },
            },
        ),
        Tool(
            name="tauri.assert_visible",
            description=(
                "Assert the matching element is displayed, or with `absent` that no such "
                "element is on screen."
            ),
            input_schema={
                "type": "object",
                "properties": {**selector_props, "absent": {"type": "boolean"}},
            },
        ),
        Tool(
            name="tauri.eval",
            description=(
                "Run JavaScript in the webview and return its value. Reaches the Rust "
                "backend through the page's own window.__TAURI_INTERNALS__.invoke."
            ),
            input_schema={
                "type": "object",
                "required": ["script"],
                "properties": {"script": {"type": "string"}, "args": {"type": "array"}},
            },
        ),
        Tool(
            name="tauri.start_video",
            description=(
                "Start recording the window by sampling screenshots. Pair with "
                "tauri.stop_video, which attaches the MP4 to the run. Needs ffmpeg."
            ),
            input_schema={
                "type": "object",
                "properties": {"interval_ms": {"type": "integer"}},
            },
        ),
        Tool(
            name="tauri.stop_video",
            description=(
                "Stop filming and attach the MP4 to the run, so a case shows the "
                "interaction rather than only its end state. Needs ffmpeg."
            ),
            input_schema={"type": "object", "properties": {}},
        ),
        Tool(
            name="tauri.screenshot",
            description="PNG screenshot of the application window.",
            input_schema={"type": "object", "properties": {}},
        ),
    ]


register_bundled_builder(PROVIDER_NAME, build_tauri_server)
