"""就绪探测 —— 绝不对没起来的服务器跑测试。

按顺序尝试下列策略，直到某一种在超时内成功：
  1. 对就绪 URL 做 HTTP 探测（任何 < 500 的响应都算“活着”）。
  2. TCP 端口可连探测（没有 health 路由时的兜底）。
  3. 就绪日志模式匹配（进程输出了已知的“监听中”行时）。

返回带成功策略的 :class:`Readiness` 结论；或返回 ``ready=False`` 并附上耗时，
使调用方能把运行标记为失败并附上启动日志。
"""

from __future__ import annotations

import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class Readiness:
    ready: bool
    strategy: str
    detail: str
    waited_ms: int


def _http_ok(url: str, timeout: float) -> bool:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status) < 500
    except urllib.error.HTTPError as exc:
        return int(exc.code) < 500  # 401/404 仍然说明服务器活着
    except (TimeoutError, urllib.error.URLError, ConnectionError, OSError):
        return False


def _port_open(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_until_ready(
    ready_url: str,
    host: str,
    port: int,
    timeout_sec: int,
    *,
    log_reader: Callable[[], str] | None = None,
    ready_log_pattern: str = "",
    poll_interval: float = 0.5,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Readiness:
    """阻塞到目标就绪或超时。"""
    start = monotonic()
    deadline = start + timeout_sec
    while monotonic() < deadline:
        if _http_ok(ready_url, timeout=min(5.0, poll_interval * 4)):
            return Readiness(True, "http", f"GET {ready_url} alive", _ms(start, monotonic))
        if _port_open(host, port, timeout=min(2.0, poll_interval * 2)):
            return Readiness(True, "port", f"tcp {host}:{port} open", _ms(start, monotonic))
        if ready_log_pattern and log_reader is not None and ready_log_pattern in log_reader():
            return Readiness(True, "log", f"matched '{ready_log_pattern}'", _ms(start, monotonic))
        sleep(poll_interval)
    return Readiness(False, "timeout", f"not ready after {timeout_sec}s", _ms(start, monotonic))


def _ms(start: float, monotonic: Callable[[], float]) -> int:
    return int((monotonic() - start) * 1000)


__all__ = ["Readiness", "wait_until_ready"]
