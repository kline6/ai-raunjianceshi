"""前端执行运行时 —— 浏览器由 Divine 负责，不由用户负责。

Divine 随包提供 Playwright 运行时（自带浏览器驱动代理），
并在首次使用时自动准备好 Playwright 包与 Chromium 二进制。测应用的人只管跑
自己的应用 —— 永远不需要自己 ``pip install playwright`` 或
``playwright install``。

``ensure_browser`` 幂等，且在一切都已缓存时很快：缺包时把 ``playwright`` 装进
当前解释器（或其 venv），然后准备 Chromium。它会在失败时给出清晰可执行的提示，
而不是让裸 ``ModuleNotFoundError`` 把工具打崩。
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass

from divine_lifecycle import pydeps


@dataclass(frozen=True)
class BrowserStatus:
    ready: bool
    detail: str


def _playwright_importable() -> bool:
    return pydeps.importable("playwright.async_api")


def _install_playwright_package(timeout_sec: int) -> BrowserStatus:
    status = pydeps.install("playwright", "playwright.async_api", timeout_sec)
    return BrowserStatus(status.ready, status.detail)


def _chromium_present() -> bool:
    """Chromium 二进制已安装则为 True（开销小，不启动浏览器）。"""
    from importlib.util import find_spec

    if find_spec("playwright") is None:
        return False
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            path = p.chromium.executable_path
        import os

        return bool(path) and os.path.exists(path)
    except Exception:
        return False


def _install_chromium(timeout_sec: int) -> BrowserStatus:
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return BrowserStatus(False, f"playwright install chromium failed: {exc}")
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        return BrowserStatus(False, "playwright install chromium failed: " + " | ".join(tail))
    return BrowserStatus(True, "chromium installed on demand")


def ensure_browser(*, auto_install: bool = True, timeout_sec: int = 600) -> BrowserStatus:
    """确保 Playwright 包 + Chromium 在当前解释器里可用。

    幂等：两者都在时走空操作的快速路径。设置 ``auto_install`` 时安装缺失的部分；
    否则只报告缺什么。
    """
    if not _playwright_importable():
        if not auto_install:
            return BrowserStatus(
                False,
                "playwright package not installed and auto-install disabled "
                f"(run: {sys.executable} -m pip install playwright)",
            )
        status = _install_playwright_package(timeout_sec)
        if not status.ready:
            return status
    if _chromium_present():
        return BrowserStatus(True, "ready")
    if not auto_install:
        return BrowserStatus(False, "chromium not installed (auto-install disabled)")
    return _install_chromium(timeout_sec)


__all__ = ["BrowserStatus", "ensure_browser"]
