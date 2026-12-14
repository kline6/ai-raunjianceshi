"""stdio MCP 命令可执行文件的跨 OS 解析。

内置服务商启动裸名，如 ``npx`` / ``node``（见
``bundled/playwright.py``）。在 Windows 上它们实际是 ``npx.cmd`` / ``node.exe``，
于是把裸名直接交给 stdio 传输会启动失败。这里在启动前
把命令解析成绝对路径。

``shutil.which`` 本身就尊重 Windows 的 ``PATHEXT`` 与绝对 / 相对路径，
所以这只是一层薄包装：能解析就解析，否则原样返回
该字符串，让传输层仍然报出有用的「未找到」错误。

"""

from __future__ import annotations

import shlex
import shutil
import sys
from pathlib import Path


def split_command(endpoint: str) -> list[str]:
    """Parse a stdio command using the host's quoting rules, without a shell."""
    if sys.platform != "win32":
        return shlex.split(endpoint)

    import ctypes
    from ctypes import wintypes

    endpoint = endpoint.strip()
    if not endpoint:
        return []
    # POSIX shlex consumes the backslashes in unquoted Windows paths.
    parse = ctypes.WinDLL("shell32", use_last_error=True).CommandLineToArgvW
    parse.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    parse.restype = ctypes.POINTER(wintypes.LPWSTR)
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [wintypes.HLOCAL]
    free.restype = wintypes.HLOCAL
    argc = ctypes.c_int()
    argv = parse(endpoint, ctypes.byref(argc))
    if not argv:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return [str(argv[i]) for i in range(argc.value)]
    finally:
        free(argv)


def resolve_command(command: str) -> str:
    """在 PATH 上为 ``command`` 返回绝对路径，否则原样返回 ``command``。

    ``# ponytail: shutil.which 已覆盖 PATHEXT 与绝对路径；这里只是薄包装``

    """
    found = shutil.which(command)
    return str(Path(found).absolute()) if found else command
