from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from divine_mcp.errors import McpToolFailed
from divine_mcp.invoker import InvokeContext
from divine_mcp.models import McpToolResult
from divine_runner.executors.step_executor import _invoke_tool


@pytest.mark.asyncio
async def test_auto_heal_uncollapse_clicks_parent_toggle_and_retries_target() -> None:
    invoker = MagicMock()
    ctx = MagicMock(spec=InvokeContext)

    # 调用 1：初次点击抛元素不可见
    # 调用 2：browser_run_code_unsafe 返回 found=True、toggleSelector='.kt-menu__toggle'
    # 调用 3：toggle_script（JS 点击）
    # 调用 4：对 toggle 的 browser_click
    # 调用 5：重试目标点击 -> 成功
    invoker.invoke = AsyncMock(
        side_effect=[
            McpToolFailed(
                "TimeoutError: 10000ms exceeded waiting for locator('a:has-text(\"Submenu\")')"
            ),
            McpToolResult(
                output={
                    "result": {
                        "found": True,
                        "isHidden": True,
                        "toggleSelector": ".kt-menu__toggle",
                    }
                },
                ok=True,
            ),
            McpToolResult(output={}, ok=True),
            McpToolResult(output={}, ok=True),
            McpToolResult(stdout="Clicked Submenu", output={"status": "clicked"}, ok=True),
        ]
    )

    res = await _invoke_tool(
        invoker=invoker,
        explicit_provider=None,
        tool="browser_click",
        arguments={"target": 'a:has-text("Submenu")'},
        ctx=ctx,
    )

    assert res.ok is True
    assert res.stdout == "Clicked Submenu"
    assert invoker.invoke.call_count == 5


@pytest.mark.asyncio
async def test_auto_heal_synthetic_dispatch_fallback() -> None:
    invoker = MagicMock()
    ctx = MagicMock(spec=InvokeContext)

    invoker.invoke = AsyncMock(
        side_effect=[
            McpToolFailed("element is not visible"),
            McpToolResult(
                output={
                    "result": {
                        "found": True,
                        "isHidden": True,
                        "toggleSelector": None,
                        "dispatched": True,
                    }
                },
                ok=True,
            ),
            Exception("still obscured"),
        ]
    )

    res = await _invoke_tool(
        invoker=invoker,
        explicit_provider=None,
        tool="browser_click",
        arguments={"target": ".obscured-btn"},
        ctx=ctx,
    )

    assert res.ok is True
    assert (res.output or {}).get("healed") == "synthetic_dispatch_click"
    assert invoker.invoke.call_count == 3


@pytest.mark.asyncio
async def test_auto_heal_re_raises_when_element_not_in_dom() -> None:
    invoker = MagicMock()
    ctx = MagicMock(spec=InvokeContext)

    invoker.invoke = AsyncMock(
        side_effect=[
            McpToolFailed("TimeoutError: 10000ms exceeded"),
            McpToolResult(
                output={"result": {"found": False, "reason": "not_in_dom"}},
                ok=True,
            ),
        ]
    )

    with pytest.raises(McpToolFailed, match="TimeoutError"):
        await _invoke_tool(
            invoker=invoker,
            explicit_provider=None,
            tool="browser_click",
            arguments={"target": "#non-existent"},
            ctx=ctx,
        )
