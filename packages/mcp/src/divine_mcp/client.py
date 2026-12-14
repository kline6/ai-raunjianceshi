"""通用异步 MCP 客户端。

对官方 ``mcp`` SDK 的薄包装，支持四种传输：

* ``stdio``      —— 子进程 + 管道（MCP 的规范传输）
* ``sse``        —— 基于 HTTP 的 Server-Sent Events（单向写 + 服务端流）
* ``ws``         —— 全双工 WebSocket
* ``in_process`` —— 已连接的内存流（内置 api-http / postgres）

单个 :class:`McpSession` 对调用方是不透明的。用 :func:`open_session`
构造一个；返回的 ``McpSession`` 暴露 ``list_tools()`` /
``call_tool(...)`` 与一个可 await 的 ``cleanup``，用来拆除会话。

生命周期：SDK 的 stdio_client（以及 SSE/WS）包装了 anyio 任务组，其
cancel scope 必须在同一个任务上进出。我们改由专用后台任务驱动每个会话，
而不是就地打开上下文管理器 —— 这样连接池 / 健康探测代码可以在
不继承发起任务 cancel scope 的前提下拥有一个会话。runner 任务持有一个
``AsyncExitStack``，其拆除完全发生在任务内部 —— 不存在跨任务的 scope 泄漏。

OpenTelemetry：每次 ``call_tool`` 都开一个 ``mcp.invoke`` span，
标注 ``mcp.provider`` 与 ``mcp.tool``。启动握手本身受
``provider.spawn_timeout_seconds`` 约束；每次工具调用受连接池 /
invoker 传入的 ``timeout_seconds`` 参数约束。

"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import mimetypes
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import structlog
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from opentelemetry import trace

from mcp import ClientSession, StdioServerParameters
from divine_mcp.errors import McpHandshakeFailed, McpToolFailed, McpToolTimeout
from divine_mcp.models import McpArtifact, McpProviderConfig, McpToolResult, McpTransport
from divine_mcp.proc import resolve_command

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

log = structlog.get_logger(__name__)
tracer = trace.get_tracer("divine.mcp.client")


#: 内嵌资源按 mime 类型对应的产物种类。其余一律为
#: CUSTOM：这些字节仍值得保留，只是没有查看器。
_RESOURCE_KINDS = (
    ("video/", "VIDEO"),
    ("image/", "SCREENSHOT"),
    ("text/html", "DOM_SNAPSHOT"),
)


def _resource_artifact(resource: object, idx: int) -> McpArtifact | None:
    """把内嵌资源块转成产物；若不含 blob 则为 None。"""
    blob = getattr(resource, "blob", None)
    if not isinstance(blob, str):
        return None
    try:
        raw = base64.b64decode(blob, validate=False)
    except (ValueError, TypeError):
        return None
    # SDK 里拼作 `mimeType`；经过一次 JSON 往返的资源
    # 可能带 `mime_type`，而两者都没有的资源仍有文件名可
    # 依据 —— 总比把每份录制都归档成不透明 blob 强。
    mime = str(
        getattr(resource, "mimeType", None)
        or getattr(resource, "mime_type", None)
        or mimetypes.guess_type(str(getattr(resource, "uri", "") or ""))[0]
        or "application/octet-stream"
    )
    kind = next((k for prefix, k in _RESOURCE_KINDS if mime.startswith(prefix)), "CUSTOM")
    uri = str(getattr(resource, "uri", "") or "")
    name = uri.rsplit("/", 1)[-1] or f"resource-{idx}"
    if "." not in name:
        name = f"{name}.{mime.split('/', 1)[-1].split('+', 1)[0] or 'bin'}"
    return McpArtifact(kind=kind, filename=name, content_type=mime, bytes=raw)


@dataclass
class McpSession:
    """单个已打开的 MCP 会话（一个底层传输 + ClientSession）。"""

    provider: McpProviderConfig
    session: ClientSession
    cleanup: Callable[[], Awaitable[None]]
    created_at: float
    last_used_at: float
    invocations: int = 0
    # 来自 MCP ``initialize`` 握手的版本字符串（serverInfo.version），
    # 记录用于出处钉定（MCP_PLUGINS 第 13 节）。服务器未通告时为
    # ``None``。
    server_version: str | None = None

    async def list_tools(self) -> list[dict[str, Any]]:
        """以普通 dict 返回通告的工具（name / description / input_schema）。"""
        result = await self.session.list_tools()
        return [
            {
                "name": t.name,
                "description": t.description or "",
                "input_schema": t.input_schema or {},
            }
            for t in result.tools
        ]

    async def call_tool(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout_seconds: float,
    ) -> McpToolResult:
        """调用 ``tool``，并把响应规范化为 :class:`McpToolResult`。

        Raises:
            McpToolTimeout: 由 :func:`asyncio.wait_for` 强制的硬超时。
            McpToolFailed: 工具返回了 ``isError=true``。

        """
        self.invocations += 1
        self.last_used_at = time.monotonic()
        start = time.perf_counter()
        with tracer.start_as_current_span("mcp.invoke") as span:
            span.set_attribute("mcp.provider", self.provider.name)
            span.set_attribute("mcp.tool", tool)
            try:
                result = await asyncio.wait_for(
                    self.session.call_tool(name=tool, arguments=arguments),
                    timeout=timeout_seconds,
                )
            except TimeoutError as exc:
                raise McpToolTimeout(
                    f"tool {tool} on {self.provider.name} timed out after {timeout_seconds}s"
                ) from exc
            duration_ms = int((time.perf_counter() - start) * 1000)
            stdout = ""
            output: dict[str, Any] = {}
            artifacts: list[McpArtifact] = []
            for idx, content in enumerate(result.content):
                ctype = getattr(content, "type", "")
                if ctype == "text":
                    stdout += getattr(content, "text", "") + "\n"
                elif ctype == "image":
                    # 上游 MCP 的 ImageContent 带 base64 的 ``data`` 载荷
                    # 与 ``mimeType``。这里把它呈现为 SCREENSHOT 产物，
                    # 好让 runner 编排器的上传管道把字节持久化到
                    # S3/MinIO，并由 API 在 ``/runs/<id>/artifacts`` 里
                    # 暴露一行记录。缺了这一步，runner 会悄悄丢弃
                    # 每一个截图块。
                    mime = getattr(content, "mimeType", None) or "image/png"
                    data_b64 = getattr(content, "data", None)
                    raw: bytes | None = None
                    if isinstance(data_b64, str):
                        try:
                            raw = base64.b64decode(data_b64, validate=False)
                        except (ValueError, TypeError):
                            raw = None
                    if raw is not None:
                        ext = "png"
                        if "/" in mime:
                            ext = mime.split("/", 1)[1].split("+", 1)[0] or "png"
                        artifacts.append(
                            McpArtifact(
                                kind="SCREENSHOT",
                                filename=f"screenshot-{idx}.{ext}",
                                content_type=mime,
                                bytes=raw,
                            )
                        )
                    else:
                        output.setdefault("blocks", []).append({"type": ctype, "data": data_b64})
                elif ctype == "resource":
                    # 内嵌资源是工具交回非图片文件的方式 —— 屏幕录制、
                    # trace。缺了这一步，blob 只能塞进 `output`，
                    # 执行不会留下任何产物，仪表盘也就没东西
                    # 可播。
                    artifact = _resource_artifact(getattr(content, "resource", None), idx)
                    if artifact is not None:
                        artifacts.append(artifact)
                    else:
                        output.setdefault("blocks", []).append({"type": ctype})
                else:
                    output.setdefault("blocks", []).append(
                        {"type": ctype, "data": getattr(content, "data", None)}
                    )
            if result.is_error:
                raise McpToolFailed(stdout.strip() or "isError=true")
            return McpToolResult(
                ok=True,
                output=output,
                stdout=stdout.strip(),
                stderr="",
                artifacts=artifacts,
                duration_ms=duration_ms,
            )


def _transport_context(provider: McpProviderConfig) -> Any:
    """为 ``provider`` 解析出特定传输的异步上下文管理器。

    返回的是未进入状态的上下文。调用方必须用 ``async with`` 驱动它。

    """
    if provider.transport == McpTransport.STDIO:
        if not provider.command:
            raise McpHandshakeFailed(f"stdio provider {provider.name} has no command configured")
        params = StdioServerParameters(
            command=resolve_command(provider.command[0]),
            args=list(provider.command[1:]),
            env={**provider.env} if provider.env else None,
        )
        return stdio_client(params)
    if provider.transport == McpTransport.SSE:
        headers = provider.config_json.get("headers", {})
        return sse_client(provider.endpoint, headers=headers)
    if provider.transport == McpTransport.WS:
        return streamable_http_client(provider.endpoint)
    if provider.transport == McpTransport.IN_PROCESS:
        # 延迟导入：内置运行时依赖 mcp.server，而 stdio/SSE/WS
        # 代码路径并不想加载它。
        from divine_mcp.bundled.in_process_runtime import in_process_client

        return in_process_client(provider)
    raise McpHandshakeFailed(f"unknown transport {provider.transport!r}")  # pragma: no cover


async def _drive_session(
    provider: McpProviderConfig,
    ready: asyncio.Future[McpSession],
    stop: asyncio.Event,
    done: asyncio.Event,
) -> None:
    """为一个会话持有传输上下文的后台 runner。

    打开传输上下文，执行受 ``spawn_timeout_seconds`` 约束的握手，
    在 ``ready`` 上发布会话，然后等待 ``stop`` 被置位再拆除
    栈。``ready`` 置位之前出的任何错都通过
    ``ready.set_exception`` 传出。

    """
    try:
        try:
            ctx = _transport_context(provider)
        except McpHandshakeFailed as exc:
            if not ready.done():
                ready.set_exception(exc)
            return

        try:
            async with AsyncExitStack() as stack:
                # 注意：绝不要把 SDK 的 stdio_client / sse_client / ws_client
                # 上下文进入包进 anyio.fail_after —— 这些上下文会打开内部
                # anyio 任务组，其 cancel scope 必须拥有外层帧，而包一层
                # fail_after 的 scope 会泄漏到内层 __aexit__ 之后，触发
                # "exit a cancel scope that isn't the current task's current
                # cancel scope"。改用 asyncio.wait_for 约束慢的那一步
                # （initialize）。
                streams = await stack.enter_async_context(ctx)
                read_stream, write_stream = streams[0], streams[1]
                session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
                init_result = await asyncio.wait_for(
                    session.initialize(), timeout=provider.spawn_timeout_seconds
                )
                server_version = getattr(getattr(init_result, "serverInfo", None), "version", None)
                now = time.monotonic()

                async def _cleanup() -> None:
                    stop.set()
                    await done.wait()

                ms = McpSession(
                    provider=provider,
                    session=session,
                    cleanup=_cleanup,
                    created_at=now,
                    last_used_at=now,
                    server_version=server_version,
                )
                if not ready.done():
                    ready.set_result(ms)
                await stop.wait()
        except TimeoutError:
            if not ready.done():
                ready.set_exception(
                    McpHandshakeFailed(
                        f"handshake with {provider.name} timed out after "
                        f"{provider.spawn_timeout_seconds}s"
                    )
                )
            else:
                log.warning("mcp.session.timeout_after_ready", provider=provider.name)
        except McpHandshakeFailed as exc:
            if not ready.done():
                ready.set_exception(exc)
        except Exception as exc:
            if not ready.done():
                ready.set_exception(
                    McpHandshakeFailed(f"handshake with {provider.name} failed: {exc}")
                )
            else:
                log.warning(
                    "mcp.session.background_error",
                    provider=provider.name,
                    error=str(exc),
                )
    finally:
        done.set()


async def open_session(provider: McpProviderConfig) -> McpSession:
    """针对 ``provider`` 打开并初始化一个 MCP 会话。

    会话的传输上下文由专用后台任务经 :func:`_drive_session` 驱动。
    连接池 / 健康检查代码可以自由地在任务之间
    传递返回的会话；唯一要求是恰好 await 一次
    ``session.cleanup()``。

    Raises:
        McpHandshakeFailed: 启动 / 初始化超出 ``spawn_timeout_seconds``
            ，或任何传输建立错误。

    """
    ready: asyncio.Future[McpSession] = asyncio.get_running_loop().create_future()
    stop = asyncio.Event()
    done = asyncio.Event()
    task = asyncio.create_task(
        _drive_session(provider, ready, stop, done),
        name=f"mcp-session:{provider.name}",
    )
    try:
        return await ready
    except BaseException:
        stop.set()
        with contextlib.suppress(Exception):
            await done.wait()
        with contextlib.suppress(BaseException):
            await task
        raise
