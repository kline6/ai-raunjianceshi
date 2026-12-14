"""内置 slint-mcp 服务商 —— 面向 Slint 应用的桌面端测试（M14）。

Slint 1.17 把 MCP 服务器*嵌入应用自身*：以 ``--features slint/mcp``
构建，并以 ``SLINT_EMIT_DEBUG_INFO=1`` 与 ``SLINT_MCP_PORT=<port>``
运行，进程就在 ``127.0.0.1:<port>/mcp`` 上通过 Streamable HTTP 提供
MCP 服务。它的工具包括 ``find_elements_by_id``、
``get_element_properties``、``click_element``、``drag_element``、
``set_element_value``、``dispatch_key_event``、``invoke_accessibility_action``、
``take_screenshot``、``start_event_recording``/``stop_event_recording`` 等
等。

所以本服务商是**桥接层，而非驱动器**。它接管应用进程，并把
Divine 稳定的 ``slint.*`` 步骤契约转译到当前运行的 Slint
版本自己的工具名上。于是即便 Slint 重命名自己的界面，测试步骤
依然存活 —— 这正是不要把 runner 直接指向应用
端点的原因。

工具面（与 :mod:`divine_mcp.providers.builtin_specs` 保持同步）：

* ``slint.launch``         —— 启动应用，等待其 MCP 端口，完成握手。
* ``slint.click``          —— 点击给定 id 的元素。
* ``slint.drag``           —— 在元素上按下，拖到另一个元素或某个
  点，释放：范围选择、滑块与重排序背后的手势。
* ``slint.set_property``   —— 设置元素的值（文本输入、滑块……）。
* ``slint.get_property``   —— 读取元素的属性。
* ``slint.element_tree``   —— 窗口元素的扁平转储，用于在你还不
  知道应用的元素 id 时编写步骤。
* ``slint.start_recording`` / ``slint.stop_recording`` —— Slint 实际
  收到的事件，以及它逐个接受还是忽略。
* ``slint.start_video`` / ``slint.stop_video`` —— 在手势执行期间对窗口
  采样并返回 MP4，于是执行记录显示的是交互过程，而不只是
  它的终态。
* ``slint.accessibility_action`` —— 对元素调用无障碍动作（``Default_``、
  ``Increment``、``Decrement``……）。
* ``slint.press_key``      —— 向焦点元素发送按键 / 文本事件。
* ``slint.assert_visible`` —— 元素存在且未完全透明。
* ``slint.assert_text``    —— 元素的标签 / 值等于或包含某字符串。
* ``slint.assert_checked`` —— 元素的选中状态匹配。
* ``slint.assert_value``   —— 元素的值等于某字符串。
* ``slint.screenshot``     —— 窗口的 PNG，以 MCP image 块返回，
  于是 runner 把它存为 ``SCREENSHOT`` 产物。
* ``slint.close``          —— 停止应用。

断言失败会抛 :class:`AssertionError`；SDK 的工具调用包装层
把它们变为 ``isError=true``，通用客户端再呈现为
:class:`McpToolFailed`。

元素寻址使用 Slint 自己的 ``Component::element-id`` id —— 设置
``SLINT_EMIT_DEBUG_INFO=1`` 时编译器会保留它们，应用侧无需任何
无障碍标注。注意 ``find_elements_by_id`` 搜索的是*后代*，
所以窗口自身的根 id 永远匹配不上；根元素要通过
``get_window_properties`` 获取。

"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import shutil
import socket
from typing import TYPE_CHECKING, Any, cast

import httpx
from mcp.types import BlobResourceContents, EmbeddedResource, ImageContent, TextContent, Tool

from divine_mcp.bundled._video import VIDEO_INTERVAL_MS, VIDEO_MAX_FRAMES, encode_video
from divine_mcp.bundled.in_process_runtime import BundledServer, register_bundled_builder

if TYPE_CHECKING:
    from collections.abc import Callable

    from divine_mcp.models import McpProviderConfig

PROVIDER_NAME = "slint-mcp"

_DEFAULT_READY_TIMEOUT = 60.0
_RPC_TIMEOUT = 30.0
# 一步等它的目标出现要花多久。UI 是异步稳定下来的 ——
# 打开面板的点击在面板渲染完成前就返回了 —— 所以解析
# 元素必须是轮询，而不是只看一眼，否则每个测试都是竞态。
_DEFAULT_WAIT_SECONDS = 15.0
# Slint 的 HTTP 传输只接受 localhost 源，而把探测 socket
# 绑到同一接口，才让「它起来了吗」这句话有意义。
_HOST = "127.0.0.1"
# 视频采样。Slint 提供的是单帧而不是流，所以这里的「视频」
# 是按定时器截图、再由 ffmpeg 拼接。5 fps 足以看清一次拖动或
# 面板打开，又足够便宜，不至于干扰被拍摄的对象。


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((_HOST, 0))
        return cast("int", sock.getsockname()[1])


def _selector(arguments: dict[str, Any]) -> tuple[str | None, str | None, int]:
    """步骤所寻址的元素：``(id, label, index)``。

    遵循 ``docs/DESKTOP_TESTING.md`` 中的选择器语法 —— 先 id，
    再无障碍标签。Slint 的 id 是组件作用域的，所以像
    ``PrimaryButton::ta`` 这样的一个 id 会匹配屏幕上该组件的每个实例；
    ``label`` 按用户实际看到的内容在它们之间挑选，``index``
    则是两者都不唯一时的兜底。

    """
    element_id = next(
        (
            arguments[k]
            for k in ("id", "element_id", "elementId", "selector")
            if isinstance(arguments.get(k), str) and arguments[k]
        ),
        None,
    )
    label = next(
        (
            arguments[k]
            for k in ("label", "accessible_label", "accessibleLabel", "text")
            if isinstance(arguments.get(k), str) and arguments[k]
        ),
        None,
    )
    if element_id is None and label is None:
        raise AssertionError(
            "no element given — pass `id` as `Component::element-id` "
            "(e.g. `ConnPicker::add-ta`) and/or `label` as its visible text"
        )
    raw_index = arguments.get("index", 0)
    return element_id, label, int(raw_index) if isinstance(raw_index, int) else 0


def _as_text(value: Any) -> str:
    """属性按文本比较：步骤里写的是 `equals: 263`，而应用可能
    对同一个东西报 263、263.0 或 "263"。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _drag_destination(arguments: dict[str, Any]) -> dict[str, Any]:
    """拖动结束于何处：一个显式坐标点，或另一个元素的选择器。

    在任何东西碰到应用之前就解析完，于是忘了手势终点的
    步骤会当场说明，而不是在之后的查找里失败。

    """
    x, y = arguments.get("x"), arguments.get("y")
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return {"x": float(x), "y": float(y)}
    destination = {
        key[3:]: arguments[key] for key in ("to_id", "to_label", "to_index") if key in arguments
    }
    if not destination:
        raise AssertionError(
            "no drag destination — pass `to_id`/`to_label` for another "
            "element, or `x` and `y` for a point"
        )
    return destination


class SlintServer:
    """内置 slint-mcp 服务商的 ``BundledServer`` 实现。

    一个实例在会话生命周期内最多拥有一个应用进程。
    ``slint.launch`` 启动它，其他工具都与它对话，``slint.close``
    与会话拆除都会停止它 —— 失败的执行不得在操作者屏幕上
    留下窗口，也不得占着端口。

    """

    def __init__(self, provider: McpProviderConfig) -> None:
        self._provider = provider
        self._proc: asyncio.subprocess.Process | None = None
        self._port: int | None = None
        self._client: httpx.AsyncClient | None = None
        self._rpc_id = 0
        self._window: dict[str, Any] | None = None
        # 一次只发一个 RPC：视频采样器与正在执行的步骤共用这个
        # 客户端，而一帧与一次连接争抢，会把该步骤正在等待的
        # 查找饿死。
        self._rpc_lock = asyncio.Lock()
        self._video_task: asyncio.Task[None] | None = None
        self._filming = False
        self._video_frames: list[bytes] = []
        self._video_interval_ms = VIDEO_INTERVAL_MS

    # ---------------------------------------------------------------- 管道

    @property
    def _url(self) -> str:
        return f"http://{_HOST}:{self._port}/mcp"

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        async with self._rpc_lock:
            return await self._rpc_locked(method, params)

    async def _rpc_locked(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """与应用的嵌入服务器完成一次 JSON-RPC 往返。

        取决于协商结果，传输层可能以纯 JSON 应答，也可能以单个
        SSE ``data:`` 帧应答，所以两种形状都接受。

        """
        if self._client is None or self._port is None:
            raise AssertionError("no application running — call `slint.launch` first")
        self._rpc_id += 1
        response = await self._client.post(
            self._url,
            json={
                "jsonrpc": "2.0",
                "id": self._rpc_id,
                "method": method,
                "params": params or {},
            },
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            timeout=_RPC_TIMEOUT,
        )
        response.raise_for_status()
        body = response.text
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            frame = next(
                (line[6:] for line in body.splitlines() if line.startswith("data: ")),
                None,
            )
            if frame is None:
                raise AssertionError(f"unparseable response from the app: {body[:200]}") from None
            payload = json.loads(frame)
        if "error" in payload:
            raise AssertionError(f"{method} failed: {payload['error']}")
        return payload.get("result")

    async def _call(self, tool: str, arguments: dict[str, Any]) -> list[dict[str, Any]]:
        """在应用上调用一个工具，返回其原始内容块。"""
        result = await self._rpc("tools/call", {"name": tool, "arguments": arguments})
        blocks = cast("list[dict[str, Any]]", (result or {}).get("content", []))
        if (result or {}).get("isError"):
            detail = next((b.get("text", "") for b in blocks if b.get("type") == "text"), "")
            raise AssertionError(f"{tool} failed: {detail[:300]}")
        # 服务器也会把参数错误报成一个纯文本块。
        for block in blocks:
            text = block.get("text", "")
            if block.get("type") == "text" and text.startswith("Error:"):
                raise AssertionError(f"{tool} failed: {text[:300]}")
        return blocks

    async def _call_json(self, tool: str, arguments: dict[str, Any]) -> Any:
        blocks = await self._call(tool, arguments)
        for block in blocks:
            if block.get("type") == "text":
                try:
                    return json.loads(block.get("text", ""))
                except json.JSONDecodeError:
                    return block.get("text")
        return None

    async def _window_handle(self) -> dict[str, Any]:
        if self._window is None:
            payload = await self._call_json("list_windows", {})
            handles = (payload or {}).get("windowHandles") or []
            if not handles:
                raise AssertionError("the application reported no windows")
            self._window = cast("dict[str, Any]", handles[0])
        return self._window

    async def _tree(self) -> list[dict[str, Any]]:
        """整个窗口的扁平元素列表，用于按标签查找。"""
        window = await self._window_handle()
        props = await self._call_json("get_window_properties", {"windowHandle": window})
        root = (props or {}).get("rootElementHandle")
        if root is None:
            raise AssertionError("the window reported no root element")
        payload = await self._call_json(
            "get_element_tree", {"elementHandle": root, "maxElements": 10000}
        )
        return cast("list[dict[str, Any]]", (payload or {}).get("elements") or [])

    @staticmethod
    def _labels_of(element: dict[str, Any]) -> list[str]:
        return [
            v
            for k in ("accessibleLabel", "accessibleValue", "accessibleDescription")
            if isinstance(v := element.get(k), str) and v
        ]

    async def _element(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """解析所寻址的元素，等待它出现。

        ``timeout_s: 0`` 表示退出轮询，用于意在断言「不存在」的步骤。

        """
        # 先一次性校验选择器：完全没指名元素的步骤是编写
        # 错误，等 15s 再报对谁都没好处。
        _selector(arguments)
        raw_timeout = arguments.get("timeout_s", _DEFAULT_WAIT_SECONDS)
        timeout = (
            float(raw_timeout) if isinstance(raw_timeout, (int, float)) else _DEFAULT_WAIT_SECONDS
        )
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            try:
                return await self._resolve(arguments)
            except AssertionError:
                if loop.time() >= deadline:
                    raise
                await asyncio.sleep(0.25)

    async def _resolve(self, arguments: dict[str, Any]) -> dict[str, Any]:
        element_id, label, index = _selector(arguments)

        if label is None:
            payload = await self._call_json(
                "find_elements_by_id",
                {"windowHandle": await self._window_handle(), "elementsId": element_id},
            )
            handles = (payload or {}).get("elementHandles") or []
            if not handles:
                raise AssertionError(
                    f"no element with id {element_id!r}. Ids are "
                    "`Component::element-id` and only exist when the app was built "
                    "with SLINT_EMIT_DEBUG_INFO=1"
                )
            if index >= len(handles):
                raise AssertionError(
                    f"{element_id!r} matched {len(handles)} element(s), asked for #{index}"
                )
            return cast("dict[str, Any]", handles[index])

        if element_id is not None:
            # 两者都给：从 id 索引出发，保留携带该标签的那些。
            # 下面的树遍历还会看到 id 索引看不到的元素 ——
            # 包括不在屏幕上的 —— 所以在手上有 id 时，
            # 索引是更忠实的来源，而点击落在屏幕外的同名孪生体
            # 上，正是这里要避免的 bug。
            payload = await self._call_json(
                "find_elements_by_id",
                {"windowHandle": await self._window_handle(), "elementsId": element_id},
            )
            candidates = (payload or {}).get("elementHandles") or []
            labelled: list[dict[str, Any]] = []
            for handle in candidates:
                props = await self._call_json("get_element_properties", {"elementHandle": handle})
                if label in self._labels_of(cast("dict[str, Any]", props or {})):
                    labelled.append(cast("dict[str, Any]", handle))
            if labelled:
                if index >= len(labelled):
                    raise AssertionError(
                        f"{label!r} matched {len(labelled)} element(s), asked for #{index}"
                    )
                return labelled[index]

        # 只按标签查找才遍历树，因为 Slint 只按 id 建索引。
        matches = [
            el
            for el in await self._tree()
            if label in self._labels_of(el)
            and (
                element_id is None
                or any(d.get("id") == element_id for d in el.get("typeNamesAndIds") or [])
            )
        ]
        if not matches:
            where = f" with id {element_id!r}" if element_id else ""
            raise AssertionError(f"no element labelled {label!r}{where}")
        if index >= len(matches):
            raise AssertionError(f"{label!r} matched {len(matches)} element(s), asked for #{index}")
        handle = matches[index].get("handle")
        if handle is None:
            raise AssertionError(f"element labelled {label!r} exposes no handle")
        return cast("dict[str, Any]", handle)

    async def _await_text(
        self, arguments: dict[str, Any], matches: Callable[[str], bool]
    ) -> tuple[bool, str]:
        """轮询元素的文本直到它匹配，或超时。

        只读一次就是竞态：改变文本的那次点击在背后的属性
        稳定之前就返回了，于是正确的断言会失败，
        取决于 runner 多快到达。截止时间与元素
        查找所用的那个一致。

        """
        raw_timeout = arguments.get("timeout_s", _DEFAULT_WAIT_SECONDS)
        timeout = (
            float(raw_timeout) if isinstance(raw_timeout, (int, float)) else _DEFAULT_WAIT_SECONDS
        )
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        actual = ""
        while True:
            try:
                actual = self._text_of(await self._properties(arguments))
            except AssertionError:
                # 还*没有*可读文本。只有它一直不出现时才值得
                # 报告 —— 元素在给它标签的那次交互之后
                # 一帧才会获得文本。
                if loop.time() >= deadline:
                    raise
                await asyncio.sleep(0.25)
                continue
            if matches(actual):
                return True, actual
            if loop.time() >= deadline:
                return False, actual
            await asyncio.sleep(0.25)

    async def _properties(self, arguments: dict[str, Any]) -> dict[str, Any]:
        handle = await self._element(arguments)
        payload = await self._call_json("get_element_properties", {"elementHandle": handle})
        return cast("dict[str, Any]", payload or {})

    async def _act_on_element(
        self, tool: str, arguments: dict[str, Any], payload: dict[str, Any]
    ) -> None:
        """调用一个接收句柄的工具；若句柄已失效则重新解析一次。

        列表在滚动或重绘时会回收句柄下的元素，应用会应答
        「引用了已被销毁的元素」。重新解析再试一次是人
        不做思考就会做的事；而让该步骤失败，会把一个正确的测试
        变成 flaky。

        """
        handle = await self._element(arguments)
        try:
            await self._call(tool, {**payload, "elementHandle": handle})
        except AssertionError as exc:
            if "destroyed" not in str(exc):
                raise
            handle = await self._element(arguments)
            await self._call(tool, {**payload, "elementHandle": handle})

    async def _centre(self, handle: dict[str, Any]) -> dict[str, float]:
        """元素的逻辑中心，即拖动瞄准的点。

        ``drag_element`` 在源元素自身中心按下，所以瞄准目标元素的
        中心，能让步骤读起来就是「把 A 拖到 B 上」，而不必
        让编写者自己去算像素。位于原点的元素其 ``absolutePosition``
        会返回空，因此默认值为 0.0。

        """
        payload = await self._call_json("get_element_properties", {"elementHandle": handle})
        props = cast("dict[str, Any]", payload or {})
        position = props.get("absolutePosition") or {}
        size = props.get("size") or {}

        def number(source: dict[str, Any], key: str) -> float:
            value = source.get(key)
            return float(value) if isinstance(value, (int, float)) else 0.0

        return {
            "x": number(position, "x") + number(size, "width") / 2,
            "y": number(position, "y") + number(size, "height") / 2,
        }

    async def _drag_target(self, destination: dict[str, Any]) -> dict[str, float]:
        """把 :func:`_drag_destination` 解析结果换成一个点。"""
        if "x" in destination and "y" in destination:
            return {"x": float(destination["x"]), "y": float(destination["y"])}
        return await self._centre(await self._element(destination))

    # ------------------------------------------------------------------- 工具

    async def _launch(self, arguments: dict[str, Any]) -> str:
        if self._proc is not None:
            raise AssertionError("an application is already running in this session")

        command = arguments.get("command") or self._provider.config_json.get("command")
        if not command:
            raise AssertionError("`command` is required — the app binary and its args")
        if isinstance(command, str):
            command = [command]
        binary = shutil.which(command[0]) or command[0]
        if not await asyncio.to_thread(os.path.exists, binary):
            raise AssertionError(f"binary not found: {command[0]}")

        port = int(arguments.get("port") or _free_port())
        env = {
            **os.environ,
            **self._provider.env,
            **(arguments.get("env") or {}),
            # 这两样才能把一个普通 Slint 二进制变成可驱动的：
            # 端口启动服务器，调试信息则让元素获得
            # 本服务商寻址所用的 id。
            "SLINT_MCP_PORT": str(port),
            "SLINT_EMIT_DEBUG_INFO": "1",
        }
        self._proc = await asyncio.create_subprocess_exec(
            binary,
            *command[1:],
            cwd=arguments.get("cwd") or None,
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._port = port
        self._client = httpx.AsyncClient()

        deadline = float(arguments.get("ready_timeout_s") or _DEFAULT_READY_TIMEOUT)
        loop = asyncio.get_running_loop()
        started = loop.time()
        while loop.time() - started < deadline:
            if self._proc.returncode is not None:
                await self._stop()
                raise AssertionError(
                    f"the application exited with code {self._proc.returncode} "
                    "before its MCP port opened"
                )
            try:
                await self._rpc(
                    "initialize",
                    {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "divine-slint-mcp", "version": "1"},
                    },
                )
                return f"application started on port {port}"
            except Exception:  # 还没起来；继续轮询
                await asyncio.sleep(0.25)

        await self._stop()
        raise AssertionError(
            f"the application did not open its MCP port within {deadline:g}s. "
            "Was it built with `--features slint/mcp`?"
        )

    async def _stop(self) -> None:
        await self._stop_sampling()
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        if self._proc is not None:
            if self._proc.returncode is None:
                self._proc.terminate()
                try:
                    await asyncio.wait_for(self._proc.wait(), timeout=5)
                except TimeoutError:
                    self._proc.kill()
                    await self._proc.wait()
            self._proc = None
        self._port = None
        self._window = None

    # ------------------------------------------------------------------- 视频

    async def _sample_frames(self) -> None:
        """按定时器对窗口截图，直到被取消。"""
        while True:
            try:
                blocks = await self._call(
                    "take_screenshot", {"windowHandle": await self._window_handle()}
                )
            except Exception:  # 丢给繁忙 UI 的一帧不该终止录制
                blocks = []
            for block in blocks:
                if block.get("type") == "image" and isinstance(block.get("data"), str):
                    with contextlib.suppress(ValueError, TypeError):
                        self._video_frames.append(base64.b64decode(block["data"], validate=False))
                    break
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
        # 拆除时不得抛错：已取消的采样器，或因繁忙 UI
        # 而死的采样器，仍然必须让会话可关闭。
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    @staticmethod
    def _text_of(properties: dict[str, Any]) -> str:
        for key in ("accessibleValue", "accessibleLabel", "accessibleDescription"):
            value = properties.get(key)
            if isinstance(value, str):
                return value
        raise AssertionError(
            "element exposes no readable text "
            f"(properties: {sorted(properties)}). Give it an accessible-label "
            "or accessible-value in the .slint source."
        )

    # ---------------------------------------------------------- BundledServer

    async def list_tools(self) -> list[Tool]:
        element = {
            "id": {
                "type": "string",
                "description": "Element id, `Component::element-id`.",
            },
            "label": {
                "type": "string",
                "description": (
                    "Visible/accessible label. Ids are component-scoped, so one "
                    "id matches every instance of that component — use this to "
                    "pick between them."
                ),
            },
            "index": {
                "type": "integer",
                "description": "Which match to use when several remain. Default 0.",
            },
            "timeout_s": {
                "type": "number",
                "description": (
                    "Seconds to wait for the element to appear. Default 15; 0 fails immediately."
                ),
            },
        }

        def tool(name: str, description: str, props: dict[str, Any], req: list[str]) -> Tool:
            return Tool(
                name=name,
                description=description,
                inputSchema={
                    "type": "object",
                    "properties": props,
                    "required": req,
                },
            )

        return [
            tool(
                "slint.launch",
                "Start the Slint application and wait for its embedded MCP "
                "server. The app must be built with `--features slint/mcp`.",
                {
                    "command": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Binary and arguments.",
                    },
                    "cwd": {"type": "string"},
                    "env": {"type": "object"},
                    "port": {"type": "integer", "description": "Default: free port."},
                    "ready_timeout_s": {"type": "number"},
                },
                [],
            ),
            tool(
                "slint.click",
                "Click an element. `double: true` for a double-click, which is "
                "how a list row is usually opened.",
                {**element, "double": {"type": "boolean"}},
                ["id"],
            ),
            tool(
                "slint.drag",
                "Press on an element, drag, release. Name a destination "
                "element with `to_id`/`to_label`, or a point with `x`/`y`. "
                "This is the gesture a click cannot stand in for: range "
                "selection across a grid, sliders, reordering.",
                {
                    **element,
                    "to_id": {
                        "type": "string",
                        "description": "Destination element id; the drag ends at its centre.",
                    },
                    "to_label": {
                        "type": "string",
                        "description": "Destination element's visible/accessible label.",
                    },
                    "to_index": {
                        "type": "integer",
                        "description": "Which destination match to use. Default 0.",
                    },
                    "x": {"type": "number", "description": "Destination x, logical pixels."},
                    "y": {"type": "number", "description": "Destination y, logical pixels."},
                    "button": {
                        "type": "string",
                        "description": "Left (default), Right, or Middle.",
                    },
                },
                ["id"],
            ),
            tool(
                "slint.set_property",
                "Set an element's value.",
                {**element, "value": {"type": "string"}},
                ["id", "value"],
            ),
            tool(
                "slint.get_property",
                "Read an element's properties.",
                dict(element),
                ["id"],
            ),
            tool(
                "slint.press_key",
                "Send text or a key to the focused element. Use Slint key names "
                "for non-printing keys, e.g. `Return`, `Tab`, `Backspace`.",
                {"text": {"type": "string"}},
                ["text"],
            ),
            tool(
                "slint.assert_visible",
                "Assert an element exists and is not fully transparent.",
                dict(element),
                ["id"],
            ),
            tool(
                "slint.assert_text",
                "Assert an element's text. `equals` by default, `contains` for a substring.",
                {
                    **element,
                    "equals": {"type": "string"},
                    "contains": {"type": "string"},
                },
                ["id"],
            ),
            tool(
                "slint.assert_checked",
                "Assert an element's checked state.",
                {**element, "checked": {"type": "boolean"}},
                ["id", "checked"],
            ),
            tool(
                "slint.assert_property",
                "Assert any property the element exposes, by dotted path — "
                "`size.width`, `absolutePosition.x`, `accessibleRole`. The way "
                "to check something the named assertions do not cover, such as "
                "a row not having moved.",
                {
                    **element,
                    "path": {
                        "type": "string",
                        "description": "Dotted path into the element's properties.",
                    },
                    "equals": {"description": "Expected value; compared as text."},
                },
                ["id", "path", "equals"],
            ),
            tool(
                "slint.assert_value",
                "Assert an element's value equals a string.",
                {**element, "equals": {"type": "string"}},
                ["id", "equals"],
            ),
            tool(
                "slint.screenshot",
                "PNG of the window, stored as a run artifact.",
                {},
                [],
            ),
            tool(
                "slint.element_tree",
                "Flat list of the window's elements — ids, labels and handles. "
                "Use it to find what to address in an app whose ids you don't "
                "know yet; every other tool takes those ids.",
                {
                    "max_elements": {
                        "type": "integer",
                        "description": "Cap on elements returned. Default 200.",
                    },
                },
                [],
            ),
            tool(
                "slint.start_recording",
                "Start recording the events the application receives. Pair it "
                "with `slint.stop_recording` around an interaction to see what "
                "the app actually got.",
                {},
                [],
            ),
            tool(
                "slint.stop_recording",
                "Stop recording and return the events since the last start, "
                "each with the result Slint gave it: `Accepted` when something "
                "handled it, `Ignored` when nothing did. This is what separates "
                '"the step never arrived" from "the app ignored it".',
                {},
                [],
            ),
            tool(
                "slint.start_video",
                "Start filming the window: screenshots on a timer, stitched "
                "into an MP4 by `slint.stop_video`. Wrap the interaction you "
                "want a reviewer to watch, not the whole run.",
                {
                    "interval_ms": {
                        "type": "integer",
                        "description": "Milliseconds between frames. Default 200 (5 fps).",
                    },
                },
                [],
            ),
            tool(
                "slint.stop_video",
                "Stop filming and attach the MP4 to the run, so the case shows "
                "the interaction instead of only its end state. Needs ffmpeg.",
                {},
                [],
            ),
            tool(
                "slint.accessibility_action",
                "Invoke an accessible action on an element, e.g. `Default_` "
                "(the element's primary action), `Increment`, `Decrement`. "
                "Reaches controls that respond to assistive tech rather than "
                "to a raw click.",
                {**element, "action": {"type": "string"}},
                ["id", "action"],
            ),
            tool("slint.close", "Stop the application.", {}, []),
        ]

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> list[TextContent | ImageContent | EmbeddedResource]:
        if name == "slint.launch":
            return [TextContent(type="text", text=await self._launch(arguments))]

        if name == "slint.close":
            await self._stop()
            return [TextContent(type="text", text="application stopped")]

        if name == "slint.screenshot":
            blocks = await self._call(
                "take_screenshot", {"windowHandle": await self._window_handle()}
            )
            # 原样透传：runner 把 image 块变成
            # SCREENSHOT 产物，Web 界面正是这样显示它们的。
            out: list[TextContent | ImageContent | EmbeddedResource] = []
            for block in blocks:
                if block.get("type") == "image":
                    out.append(
                        ImageContent(
                            type="image",
                            data=block.get("data", ""),
                            mimeType=block.get("mimeType", "image/png"),
                        )
                    )
                elif block.get("type") == "text":
                    out.append(TextContent(type="text", text=block.get("text", "")))
            return out

        if name == "slint.press_key":
            text = arguments.get("text")
            if not isinstance(text, str) or not text:
                raise AssertionError("`text` is required")
            await self._call(
                "dispatch_key_event",
                {"windowHandle": await self._window_handle(), "text": text},
            )
            return [TextContent(type="text", text=f"sent {text!r}")]

        if name == "slint.start_video":
            if self._filming:
                raise AssertionError("already filming — call `slint.stop_video` first")
            raw_interval = arguments.get("interval_ms", VIDEO_INTERVAL_MS)
            self._video_interval_ms = (
                int(raw_interval)
                if isinstance(raw_interval, int) and raw_interval > 0
                else VIDEO_INTERVAL_MS
            )
            self._video_frames = []
            await self._window_handle()  # 在这里失败，而不是在采样器里
            self._filming = True
            self._video_task = asyncio.create_task(self._sample_frames())
            return [TextContent(type="text", text="filming the window")]

        if name == "slint.stop_video":
            if not self._filming:
                raise AssertionError("not filming — call `slint.start_video` first")
            await self._stop_sampling()
            frames, self._video_frames = self._video_frames, []
            if not frames:
                raise AssertionError("no frames were captured")
            video = await asyncio.to_thread(
                encode_video, frames, self._video_interval_ms, tool="slint.stop_video"
            )
            return [
                TextContent(type="text", text=f"captured {len(frames)} frame(s)"),
                EmbeddedResource(
                    type="resource",
                    resource=BlobResourceContents(
                        uri="slint://window/recording.mp4",
                        mimeType="video/mp4",
                        blob=base64.b64encode(video).decode(),
                    ),
                ),
            ]

        if name == "slint.start_recording":
            await self._call("start_event_recording", {})
            return [TextContent(type="text", text="recording events")]

        if name == "slint.stop_recording":
            recorded = await self._call_json("stop_event_recording", {})
            return [TextContent(type="text", text=json.dumps(recorded or {}, indent=2))]

        if name == "slint.element_tree":
            raw_cap = arguments.get("max_elements", 200)
            cap = int(raw_cap) if isinstance(raw_cap, int) and raw_cap > 0 else 200
            elements = [
                {
                    "ids": [d.get("id") for d in el.get("typeNamesAndIds") or []],
                    "labels": self._labels_of(el),
                    "handle": el.get("handle"),
                }
                for el in (await self._tree())[:cap]
            ]
            return [TextContent(type="text", text=json.dumps(elements, indent=2))]

        target = _selector(arguments)[0] or _selector(arguments)[1] or "element"

        if name == "slint.click":
            double = bool(arguments.get("double"))
            how_args = {"action": "DoubleClick"} if double else {}
            await self._act_on_element("click_element", arguments, how_args)
            how = "double-clicked" if double else "clicked"
            return [TextContent(type="text", text=f"{how} {target}")]

        if name == "slint.drag":
            # 两端都在解析任一端之前完成校验，于是只指名了其中一端
            # 的步骤会被告知这一点，而不是被告知应用缺失。
            wanted = _drag_destination(arguments)
            # 先解析终点：它要花一次查找，而句柄在它所在的行被
            # 回收的那一刻就失效了。源句柄是 `drag_element` 真正
            # 解引用的那个，所以最后再取。
            destination = await self._drag_target(wanted)
            payload: dict[str, Any] = {"target": destination}
            button = arguments.get("button")
            if isinstance(button, str) and button:
                payload["button"] = button
            await self._act_on_element("drag_element", arguments, payload)
            return [
                TextContent(
                    type="text",
                    text=f"dragged {target} to ({destination['x']:.0f}, {destination['y']:.0f})",
                )
            ]

        if name == "slint.accessibility_action":
            action = arguments.get("action")
            if not isinstance(action, str) or not action:
                raise AssertionError("`action` is required")
            await self._call(
                "invoke_accessibility_action",
                {"elementHandle": await self._element(arguments), "action": action},
            )
            return [TextContent(type="text", text=f"invoked {action} on {target}")]

        if name == "slint.set_property":
            value = arguments.get("value")
            if not isinstance(value, str):
                raise AssertionError("`value` is required")
            await self._call(
                "set_element_value",
                {"elementHandle": await self._element(arguments), "value": value},
            )
            return [TextContent(type="text", text=f"set {target} to {value!r}")]

        if name == "slint.get_property":
            props = await self._properties(arguments)
            return [TextContent(type="text", text=json.dumps(props, indent=2))]

        if name == "slint.assert_visible":
            props = await self._properties(arguments)
            opacity = props.get("computedOpacity", 1.0)
            if not isinstance(opacity, (int, float)) or opacity <= 0:
                raise AssertionError(f"{target} is not visible (opacity {opacity})")
            return [TextContent(type="text", text=f"{target} is visible")]

        if name == "slint.assert_text":
            if "contains" in arguments:
                needle = str(arguments["contains"])
                ok, actual = await self._await_text(arguments, lambda text: needle in text)
                if not ok:
                    raise AssertionError(
                        f"{target}: expected text containing {needle!r}, got {actual!r}"
                    )
            else:
                expected = str(arguments.get("equals", ""))
                ok, actual = await self._await_text(arguments, lambda text: text == expected)
                if not ok:
                    raise AssertionError(f"{target}: expected text {expected!r}, got {actual!r}")
            return [TextContent(type="text", text=f"{target} text matched")]

        if name == "slint.assert_property":
            path = str(arguments.get("path") or "")
            if not path:
                raise AssertionError("`path` is required, e.g. `absolutePosition.x`")
            found: Any = await self._properties(arguments)
            for part in path.split("."):
                if not isinstance(found, dict) or part not in found:
                    raise AssertionError(
                        f"{target} exposes no {path!r} (has: {sorted(found)})"
                        if isinstance(found, dict)
                        else f"{target}: {path!r} runs past a leaf value"
                    )
                found = found[part]
            actual = _as_text(found)
            expected = _as_text(arguments.get("equals"))
            if actual != expected:
                raise AssertionError(f"{target}: {path} is {actual!r}, expected {expected!r}")
            return [TextContent(type="text", text=f"{target} {path} == {actual}")]

        if name == "slint.assert_value":
            expected = str(arguments.get("equals", ""))
            ok, actual = await self._await_text(arguments, lambda text: text == expected)
            if not ok:
                raise AssertionError(f"{target}: expected value {expected!r}, got {actual!r}")
            return [TextContent(type="text", text=f"{target} value matched")]

        if name == "slint.assert_checked":
            props = await self._properties(arguments)
            if "accessibleChecked" not in props:
                raise AssertionError(f"{target} exposes no checked state")
            is_checked = bool(props["accessibleChecked"])
            want_checked = bool(arguments.get("checked"))
            if is_checked != want_checked:
                raise AssertionError(f"{target}: expected checked={want_checked}, got {is_checked}")
            return [TextContent(type="text", text=f"{target} checked matched")]

        raise AssertionError(f"unknown tool: {name}")

    async def aclose(self) -> None:
        await self._stop()


def build_slint_server(provider: McpProviderConfig) -> BundledServer:
    return SlintServer(provider)


register_bundled_builder(PROVIDER_NAME, build_slint_server)
