"""跨 OS 的 stdio 命令解析测试。"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

from divine_mcp.proc import resolve_command, split_command


def test_resolve_command_returns_absolute_for_path_on_disk() -> None:
    resolved = resolve_command(sys.executable)
    assert Path(resolved).is_absolute()
    assert Path(resolved).exists()


def test_resolve_command_finds_bare_name_on_path(tmp_path: Path) -> None:
    exe = tmp_path / ("faketool.EXE" if os.name == "nt" else "faketool")
    exe.write_text("#!/bin/sh\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    old = os.environ.get("PATH", "")
    os.environ["PATH"] = f"{tmp_path}{os.pathsep}{old}"
    try:
        assert Path(resolve_command("faketool")) == exe
    finally:
        os.environ["PATH"] = old


def test_split_command_preserves_quoted_and_native_paths() -> None:
    if sys.platform == "win32":
        command = r'"C:\Program Files\Python\python.exe" D:\test\server.py "测试 项目" ""'
        assert split_command(command) == [
            r"C:\Program Files\Python\python.exe", r"D:\test\server.py", "测试 项目", ""
        ]
    else:
        assert split_command(r"python 'my script.py' some\ path") == [
            "python", "my script.py", "some path"
        ]
    assert split_command("  ") == []


def test_resolve_command_returns_input_when_missing() -> None:
    # 未知命令原样透传，于是传输层会报出错误。
    assert resolve_command("definitely-not-a-real-binary-xyz") == (
        "definitely-not-a-real-binary-xyz"
    )
