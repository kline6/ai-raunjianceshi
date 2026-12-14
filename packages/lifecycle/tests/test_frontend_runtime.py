"""按需 Playwright 供给 + 浏览器工具守卫的单元测试。

密闭：不真跑 pip、不启浏览器。pip argv 选择逻辑本身在
``pydeps`` 里，由 ``test_pydeps.py`` 覆盖；这里断言供给失败时
浏览器工具会降级为干净的错误包络，而不是崩溃。

"""

from __future__ import annotations

import divine_lifecycle.frontend_runtime as fr
from divine_lifecycle.blackbox import mcp as bbmcp
from divine_lifecycle.frontend_runtime import BrowserStatus


def test_ensure_browser_no_autoinstall_reports_missing(monkeypatch) -> None:
    monkeypatch.setattr(fr, "_playwright_importable", lambda: False)
    status = fr.ensure_browser(auto_install=False)
    assert status.ready is False
    assert "playwright" in status.detail.lower()


def test_browser_tool_degrades_gracefully(monkeypatch) -> None:
    # 核心回归：浏览器工具**绝不能**抛 ModuleNotFoundError。
    # 供给失败时它返回 success=False 并附带原因。
    monkeypatch.setattr(
        bbmcp, "ensure_browser", lambda **_: BrowserStatus(False, "no pip, offline")
    )
    guarded = bbmcp.BLACKBOX_TOOLS["blackbox_discover_app"]
    out = guarded(url="https://example.test")
    assert out["success"] is False
    assert "browser runtime unavailable" in out["summary"]
    assert out["errors"] == ["no pip, offline"]


def test_nonbrowser_tool_is_not_gated() -> None:
    # summarize 只读已保存的 JSON —— 不得被该守卫包裹。
    assert (
        bbmcp.BLACKBOX_TOOLS["blackbox_summarize_findings"]
        is (bbmcp._RAW_BLACKBOX_TOOLS["blackbox_summarize_findings"])
    )


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
