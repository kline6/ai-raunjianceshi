"""进行中的 OAuth 登录状态，被 Divine 登录的每个服务商共享。

浏览器重定向登录中与另一端是哪个服务商无关的部分：
待处理流程存储及其 TTL 清扫、绑定回环监听器，
以及读取其上的那唯一一个决定结局的请求。

最后这部分看似平凡，其实不是。浏览器对它正在访问的来源会开不止一个
连接——只发送空内容的投机性预连接，以及回复渲染后
一次 ``/favicon.ico`` 抓取——而重定向
必须是单次使用，使一次刷新无法覆盖第一次捕获的内容。
弄错的话，一次登录会在成功之后几毫秒失败。这件事值得
只做一遍，而不是每个服务商各做一遍。

留在各服务商自己服务里的是其状态机：提供哪些传输方式、
如何轮询，以及 ``finish`` 存储什么。
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final
from urllib.parse import parse_qs, urlsplit

import structlog

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from divine_core.oauth import OAuthTokens

log = structlog.get_logger(__name__)

#: 未完成登录在清扫丢弃前保留多久。
FLOW_TTL: Final = timedelta(minutes=15)


class OAuthLoginError(Exception):
    """登录步骤失败。``code`` 是面向 API 的错误码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class PendingFlow:
    """一次进行中的登录。完成或过期后即被丢弃。

        服务商子类化它来加入自己传输方式所需的东西。
    """

    workspace_id: str
    started_at: datetime
    state: str | None = None
    code_verifier: str | None = None
    redirect_uri: str | None = None
    authorize_url: str | None = None
    #: 重定向落位后由回调监听器填充。
    callback_code: str | None = None
    #: code 兑换后置位；``finish`` 消费它。
    tokens: OAuthTokens | None = None
    error: str | None = None
    #: 流程结束时需关闭的回调监听器。
    closers: list[asyncio.AbstractServer] = field(default_factory=list)

    @property
    def expired(self) -> bool:
        return datetime.now(tz=UTC) - self.started_at > FLOW_TTL

    def shutdown(self) -> None:
        """若本流程开启过回调端口，则释放它。

                故意做成同步：``Server.close()`` 已释放监听
                socket，而每条结束流程的路径——包括 TTL 清扫——都
                必须能调用它。可等待的拆除正是回调端口在登录失败后
                仍被占用、从而阻塞之后每一次登录的原因。
        """
        for server in self.closers:
            with contextlib.suppress(Exception):
                server.close()
        self.closers.clear()


# ponytail：模块级存储 + TTL 清扫。等 API
# 跑起多个 worker 的那天就搬到 Redis——在 worker A 上开始的流程对 B 不可见。
FLOWS: dict[str, PendingFlow] = {}


def drop(flow_id: str) -> None:
    """遗忘一个流程并释放它持有的任何东西。"""
    flow = FLOWS.pop(flow_id, None)
    if flow is not None:
        flow.shutdown()


def prune() -> None:
    """丢弃用户再没回来的每个流程。"""
    for flow_id, flow in list(FLOWS.items()):
        if flow.expired:
            drop(flow_id)


async def bind_loopback_listener(
    handle: Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]],
    *,
    ports: tuple[int, ...] | None = None,
) -> tuple[asyncio.AbstractServer, int]:
    """在回环上绑定 OAuth 重定向监听器，并返回它与端口。

        ``ports`` 是客户端的重定向 URI 允许列表，按顺序尝试。当服务商
        接受任意回环端口、临时端口即可时传 ``None``——
        Google 桌面应用客户端正是如此，而 ChatGPT 不是。
    """
    if ports is None:
        server = await asyncio.start_server(handle, host="127.0.0.1", port=0)
        return server, server.sockets[0].getsockname()[1]

    last_error: OSError | None = None
    for port in ports:
        try:
            server = await asyncio.start_server(handle, host="127.0.0.1", port=port)
        except OSError as exc:
            last_error = exc
            continue
        return server, port
    raise OAuthLoginError(
        "CALLBACK_PORT_BUSY",
        f"ports {ports} are all in use; sign in another way ({last_error})",
    )


async def read_callback(
    reader: asyncio.StreamReader,
    flow: PendingFlow,
    *,
    callback_path: str,
    event: str,
) -> bytes:
    """解释回调端口上的一个请求；返回要发送的回复。

        只有发往 ``callback_path`` 的请求才能决定流程结局；
        预连接或 favicon 抓取会被应答并忽略。``event`` 作为日志键前缀，
        使某个服务商的登录始终可被 grep 到。
    """
    request_line = (await reader.readline()).decode("latin-1", errors="replace")
    parts = request_line.split(" ")
    if len(parts) < 2:
        # 一次从未发送请求行的预连接。无需应答。
        return b""

    target = urlsplit(parts[1])
    params = parse_qs(target.query)
    if target.path != callback_path:
        log.debug(f"{event}.callback_ignored", path=target.path)
        return NOT_FOUND_PAGE

    # 重定向是单次使用的：一旦落位，重复（刷新，或
    # 第二个标签页）不得覆盖第一次捕获的内容。
    if flow.callback_code is not None or flow.tokens is not None:
        return SUCCESS_PAGE

    code = (params.get("code") or [""])[0]
    state = (params.get("state") or [""])[0]
    if not code:
        provider_error = (params.get("error") or [""])[0]
        flow.error = provider_error or "the sign-in was cancelled or returned no code"
        log.info(f"{event}.callback_without_code", provider_error=provider_error)
        return FAILURE_PAGE
    if state != flow.state:
        flow.error = "the sign-in could not be matched to this request (state mismatch)"
        log.warning(f"{event}.callback_state_mismatch")
        return FAILURE_PAGE

    flow.callback_code = code
    return SUCCESS_PAGE


def _page(status: str, body: str) -> bytes:
    """一次性 HTTP 响应。内联图标使浏览器不再额外请求它。"""
    html = (
        "<!doctype html><title>Divine</title>"
        "<link rel='icon' href='data:,'>"
        "<body style='font:14px system-ui;padding:3rem'>"
        f"<p>{body}</p>"
    )
    return (
        f"HTTP/1.1 {status}\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        f"Content-Length: {len(html.encode())}\r\n"
        "Connection: close\r\n\r\n"
        f"{html}"
    ).encode()


SUCCESS_PAGE: Final = _page("200 OK", "Signed in. You can close this tab and return to Divine.")
FAILURE_PAGE: Final = _page("400 Bad Request", "Sign-in failed. Return to Divine for the details.")
NOT_FOUND_PAGE: Final = _page("404 Not Found", "Nothing here.")
