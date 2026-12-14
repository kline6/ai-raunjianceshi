"""被测服务器进程管理器。

以独立进程组拉起被测应用（``server.startCommand``），使*整棵*进程树
（npm → tsx → node）都能被拆除；把输出流式写入内存环形缓冲，用于就绪日志
识别与失败诊断；并以优雅方式停止（SIGTERM → SIGKILL）。面向 POSIX
（开发目标是 darwin/linux）。
"""

from __future__ import annotations

import contextlib
import os
import shlex
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


@dataclass
class ManagedProcess:
    popen: subprocess.Popen[bytes]
    _buffer: deque[str]
    _lock: threading.Lock

    def log_text(self) -> str:
        with self._lock:
            return "".join(self._buffer)

    def tail(self, lines: int = 40) -> str:
        text = self.log_text()
        return "\n".join(text.splitlines()[-lines:])

    @property
    def alive(self) -> bool:
        return self.popen.poll() is None

    @property
    def returncode(self) -> int | None:
        return self.popen.poll()


class ProcessManager:
    """启动/停止单个目标服务器。"""

    def __init__(self, *, buffer_chars: int = 200_000) -> None:
        self._proc: ManagedProcess | None = None
        self._buffer_chars = buffer_chars
        self._reader: threading.Thread | None = None

    def start(self, command: str, cwd: Path, env: dict[str, str]) -> ManagedProcess:
        full_env = {**os.environ, **env}
        buffer: deque[str] = deque()
        lock = threading.Lock()
        char_count = {"n": 0}

        popen = subprocess.Popen(
            shlex.split(command),
            cwd=str(cwd),
            env=full_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # 独立进程组，便于干净拆除
        )
        managed = ManagedProcess(popen=popen, _buffer=buffer, _lock=lock)

        def _drain() -> None:
            stream = popen.stdout
            if stream is None:
                return
            for raw in iter(stream.readline, b""):
                chunk = raw.decode("utf-8", errors="replace")
                with lock:
                    buffer.append(chunk)
                    char_count["n"] += len(chunk)
                    while char_count["n"] > self._buffer_chars and buffer:
                        char_count["n"] -= len(buffer.popleft())

        reader = threading.Thread(target=_drain, daemon=True)
        reader.start()
        self._proc = managed
        self._reader = reader
        return managed

    def stop(self, grace_sec: int = 5) -> None:
        if self._proc is None:
            return
        popen = self._proc.popen
        if popen.poll() is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(os.getpgid(popen.pid), signal.SIGTERM)
            deadline = time.monotonic() + grace_sec
            while time.monotonic() < deadline and popen.poll() is None:
                time.sleep(0.1)
            if popen.poll() is None:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(os.getpgid(popen.pid), signal.SIGKILL)
        self._proc = None

    @property
    def current(self) -> ManagedProcess | None:
        return self._proc


__all__ = ["ManagedProcess", "ProcessManager"]
