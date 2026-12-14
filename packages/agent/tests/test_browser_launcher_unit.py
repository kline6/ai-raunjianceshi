"""有头（headed）浏览器启动器模块的单元测试。"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

import pytest
from divine_agent.generators.browser_launcher import (
    close_headed_browser,
    has_active_headed_browser,
    is_display_available,
    launch_headed_browser,
)


def test_is_display_available_darwin(monkeypatch: pytest.MonkeyPatch) -> None:
    """在 darwin 或 win32 且非 CI 环境下，显示可用。"""
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("DIVINE_FORCE_HEADED", raising=False)
    monkeypatch.setattr("sys.platform", "darwin")
    assert is_display_available() is True


def test_is_display_available_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI 为真且未设置 DIVINE_FORCE_HEADED 时，显示不可用。"""
    monkeypatch.setenv("CI", "true")
    monkeypatch.delenv("DIVINE_FORCE_HEADED", raising=False)
    assert is_display_available() is False

    # 但若强制，则返回 True（或检查显示）
    monkeypatch.setenv("DIVINE_FORCE_HEADED", "true")
    monkeypatch.setattr("sys.platform", "darwin")
    assert is_display_available() is True


def test_is_display_available_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    """在 Linux 上取决于 DISPLAY 或 WAYLAND_DISPLAY 环境变量。"""
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr("sys.platform", "linux")

    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert is_display_available() is False

    monkeypatch.setenv("DISPLAY", ":0")
    assert is_display_available() is True

    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert is_display_available() is True


@pytest.mark.asyncio
async def test_launch_and_close_headed_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """launch_headed_browser 创建后台任务，close_headed_browser 终止它。"""
    monkeypatch.setattr(
        "divine_agent.generators.browser_launcher.is_display_available", lambda: True
    )

    session_id = "rec_test_lifecycle_123"

    # mock 掉浏览器循环，免得这个单测真的起 Playwright
    async def _mock_loop(
        sess_id: str, *args: object, close_event: asyncio.Event, **kwargs: object
    ) -> None:
        await close_event.wait()

    with patch(
        "divine_agent.generators.browser_launcher._run_headed_browser_loop", side_effect=_mock_loop
    ):
        launched = await launch_headed_browser(
            session_id=session_id,
            start_url="https://app.example.com",
            api_url="http://localhost:8000/api/v1",
            workspace_id="ws_test",
        )
        assert launched is True
        assert has_active_headed_browser(session_id) is True

        # 关闭浏览器
        await close_headed_browser(session_id)
        assert has_active_headed_browser(session_id) is False


@pytest.mark.asyncio
async def test_launch_skipped_when_no_display(monkeypatch: pytest.MonkeyPatch) -> None:
    """显示不可用时 launch_headed_browser 立即返回 False。"""
    monkeypatch.setattr(
        "divine_agent.generators.browser_launcher.is_display_available", lambda: False
    )
    launched = await launch_headed_browser(
        session_id="rec_no_display",
        start_url="https://app.example.com",
        api_url="http://localhost:8000/api/v1",
    )
    assert launched is False
    assert has_active_headed_browser("rec_no_display") is False


@pytest.mark.asyncio
async def test_native_event_bridge_callback() -> None:
    """_run_headed_browser_loop 暴露 __divine_native_post_event__ 并转发给 on_event。"""
    import json
    from unittest.mock import AsyncMock, MagicMock, patch

    from divine_agent.generators.browser_launcher import _run_headed_browser_loop

    received_events: list[dict[str, Any]] = []

    async def _on_event(evt: dict[str, Any]) -> None:
        received_events.append(evt)

    close_event = asyncio.Event()
    exposed_callbacks: dict[str, Any] = {}

    mock_context = AsyncMock()
    mock_context.pages = []
    mock_context.on = MagicMock()

    def _expose(name: str, fn: Any) -> None:
        exposed_callbacks[name] = fn

    mock_context.expose_function.side_effect = _expose

    mock_page = AsyncMock()
    mock_page.on = MagicMock()
    mock_context.new_page.return_value = mock_page

    mock_browser = AsyncMock()
    mock_browser.on = MagicMock()
    mock_browser.new_context.return_value = mock_context

    mock_p = AsyncMock()
    mock_p.chromium.launch.return_value = mock_browser

    with patch("playwright.async_api.async_playwright") as mock_ap:
        mock_cm = AsyncMock()
        mock_cm.start = AsyncMock(return_value=mock_p)
        mock_cm.__aexit__ = AsyncMock()
        mock_ap.return_value = mock_cm

        task = asyncio.create_task(
            _run_headed_browser_loop(
                session_id="rec_native_test",
                start_url="https://example.com",
                api_url="http://localhost:8000/api/v1",
                workspace_id="ws_native",
                agent_script="",
                close_event=close_event,
                on_event=_on_event,
            )
        )

        for _ in range(50):
            if "__divine_native_post_event__" in exposed_callbacks:
                break
            await asyncio.sleep(0.01)

        assert "__divine_native_post_event__" in exposed_callbacks
        bridge_fn = exposed_callbacks["__divine_native_post_event__"]

        # 用 json 字符串调用
        res = await bridge_fn(json.dumps({"kind": "click", "selector": "#test-btn"}))
        assert res == {"ok": True}

        # 用 dict 调用
        res2 = await bridge_fn({"kind": "type", "selector": "#input-txt", "text": "hello"})
        assert res2 == {"ok": True}

        close_event.set()
        await task

    assert len(received_events) == 2
    assert received_events[0] == {"kind": "click", "selector": "#test-btn"}
    assert received_events[1] == {"kind": "type", "selector": "#input-txt", "text": "hello"}
