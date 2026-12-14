"""面向长时间测试执行的跨平台系统防睡眠（Wake-Lock）。

在自动化测试执行期间（例如 30 分钟端到端套件或分块生成用例）
阻止操作系统进入空闲睡眠。
支持 macOS（caffeinate）、Windows（SetThreadExecutionState）与 Linux（systemd-inhibit）。
在受限或无头环境（CI / Docker）中优雅地失败放行（fail open）。
"""

from __future__ import annotations

import atexit
import contextlib
import os
import platform
import subprocess
import threading
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

log = structlog.get_logger(__name__)

# Windows SetThreadExecutionState 标志位
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
# Windows SetThreadExecutionState 的线程安全引用计数，防止
# 同一线程上的并发执行互相重置对方的 wake-lock
_windows_lock_refcount = 0
_windows_lock_mutex = threading.Lock()


def _is_headless_or_container() -> bool:
    """检查是否运行在容器或无头服务器环境中。"""
    if os.path.exists("/.dockerenv") or ("CONTAINER" in os.environ or "container" in os.environ):
        return True
    return bool(
        platform.system() == "Linux"
        and not os.environ.get("DISPLAY")
        and not os.environ.get("WAYLAND_DISPLAY")
        and not os.environ.get("XDG_CURRENT_DESKTOP")
    )


class _SleepInhibitor:
    """管理平台特定的睡眠抑制状态。"""

    def __init__(self, reason: str = "Divine test run execution") -> None:
        self.reason = reason
        self._proc: subprocess.Popen[Any] | None = None
        self._active = False
        self._system = platform.system()

    def _on_acquired(self) -> None:
        self._active = True
        with contextlib.suppress(Exception):
            atexit.register(self.release)

    def acquire(self) -> bool:
        """获取操作系统级睡眠抑制锁。"""
        if self._active:
            return True

        try:
            if _is_headless_or_container():
                log.debug("wake_lock.skipped_headless_or_container")
                return False

            if self._system == "Darwin":
                # macOS：caffeinate -i 阻止空闲睡眠；-w <pid> 把它绑定到我们的进程。
                pid = os.getpid()
                self._proc = subprocess.Popen(
                    ["caffeinate", "-i", "-s", "-w", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._on_acquired()
                log.info("wake_lock.acquired", system="Darwin", mechanism="caffeinate", pid=pid)
                return True

            elif self._system == "Windows":
                # Windows：经 Win32 kernel32 调 SetThreadExecutionState，配合线程引用计数
                import ctypes

                kernel32 = getattr(ctypes, "windll", None)
                if kernel32 and hasattr(kernel32, "kernel32"):
                    global _windows_lock_refcount
                    with _windows_lock_mutex:
                        _windows_lock_refcount += 1
                        if _windows_lock_refcount == 1:
                            kernel32.kernel32.SetThreadExecutionState(
                                _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED
                            )
                    self._on_acquired()
                    log.info(
                        "wake_lock.acquired",
                        system="Windows",
                        mechanism="SetThreadExecutionState",
                    )
                    return True
                log.debug("wake_lock.windows_ctypes_unavailable")
                return False

            elif self._system == "Linux":
                # Linux：若有 systemd-inhibit 就用它
                try:
                    self._proc = subprocess.Popen(
                        [
                            "systemd-inhibit",
                            "--what=idle",
                            "--who=divine",
                            f"--why={self.reason}",
                            "sleep",
                            "86400",
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    self._on_acquired()
                    log.info("wake_lock.acquired", system="Linux", mechanism="systemd-inhibit")
                    return True
                except FileNotFoundError:
                    # 没有 systemd-inhibit 的最小 Linux 容器 / 无头服务器
                    log.debug("wake_lock.linux_systemd_inhibit_not_found")
                    return False

        except Exception as exc:
            # 失败放行：绝不因为 wake-lock 获取失败而中断用户的测试执行
            log.warning("wake_lock.acquire_failed", error=str(exc))
            return False

        return False

    def release(self) -> None:
        """释放操作系统级睡眠抑制锁。"""
        if not self._active:
            return

        with contextlib.suppress(Exception):
            atexit.unregister(self.release)

        try:
            if self._proc is not None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=1.0)
                except (subprocess.TimeoutExpired, ProcessLookupError, OSError):
                    with contextlib.suppress(Exception):
                        self._proc.kill()
                self._proc = None

            if self._system == "Windows":
                import ctypes

                kernel32 = getattr(ctypes, "windll", None)
                if kernel32 and hasattr(kernel32, "kernel32"):
                    global _windows_lock_refcount
                    with _windows_lock_mutex:
                        if _windows_lock_refcount > 0:
                            _windows_lock_refcount -= 1
                            if _windows_lock_refcount == 0:
                                kernel32.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)

            log.info("wake_lock.released", system=self._system)
        except Exception as exc:
            log.debug("wake_lock.release_error", error=str(exc))
        finally:
            self._active = False

    @property
    def is_active(self) -> bool:
        return self._active


@contextlib.contextmanager
def prevent_sleep(reason: str = "Divine test run execution") -> Iterator[_SleepInhibitor]:
    """在代码块期间抑制系统空闲睡眠的同步上下文管理器。"""
    inhibitor = _SleepInhibitor(reason=reason)
    inhibitor.acquire()
    try:
        yield inhibitor
    finally:
        inhibitor.release()


@contextlib.asynccontextmanager
async def async_prevent_sleep(
    reason: str = "Divine test run execution",
) -> AsyncIterator[_SleepInhibitor]:
    """在代码块期间抑制系统空闲睡眠的异步上下文管理器。"""
    inhibitor = _SleepInhibitor(reason=reason)
    inhibitor.acquire()
    try:
        yield inhibitor
    finally:
        inhibitor.release()
