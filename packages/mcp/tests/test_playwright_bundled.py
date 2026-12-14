""":mod:`divine_mcp.bundled.playwright` 的单元测试（M1c Task 7）。

这些测试只覆盖元数据层 —— 从不拉起 ``npx``。唯一一次集成
往返被 ``PLAYWRIGHT_MCP_REAL=1`` 环境变量门禁住，
默认跳过，于是 CI 不需要 Node 与网络出口。

"""

from __future__ import annotations

import os

import pytest
from divine_mcp.bundled.playwright import (
    DECLARED_TOOLS,
    PLAYWRIGHT_COMMAND,
    PLAYWRIGHT_SPEC,
    bootstrap_playwright_provider,
)
from divine_mcp.models import McpProviderConfig, McpToolSchema, McpTransport

EXPECTED_TOOL_NAMES: set[str] = {
    "browser_navigate",
    "browser_click",
    "browser_type",
    "browser_take_screenshot",
    "browser_evaluate",
    "browser_wait_for",
    "browser_snapshot",
    "browser_hover",
    "browser_press_key",
    "browser_select_option",
}


def test_playwright_command_is_npx_invocation() -> None:
    """``-y`` 必须放在包名之前，否则 npx 会提示并卡死。"""
    assert PLAYWRIGHT_COMMAND[0] == "npx"
    assert "-y" in PLAYWRIGHT_COMMAND
    assert PLAYWRIGHT_COMMAND.index("-y") < PLAYWRIGHT_COMMAND.index("@playwright/mcp@latest")
    # chromium 是唯一在每种 runner 平台上都有保证的浏览器
    # （Chrome channel 没有 linux/arm64 构建）。
    assert PLAYWRIGHT_COMMAND.index("--browser") > PLAYWRIGHT_COMMAND.index(
        "@playwright/mcp@latest"
    )
    assert PLAYWRIGHT_COMMAND[PLAYWRIGHT_COMMAND.index("--browser") + 1] == "chromium"
    assert "--isolated" in PLAYWRIGHT_COMMAND
    assert "--allow-unrestricted-file-access" not in PLAYWRIGHT_COMMAND


def test_playwright_spec_basic_fields() -> None:
    assert isinstance(PLAYWRIGHT_SPEC, McpProviderConfig)
    assert PLAYWRIGHT_SPEC.name == "playwright-mcp"
    assert PLAYWRIGHT_SPEC.kind == "playwright-mcp"
    assert PLAYWRIGHT_SPEC.transport is McpTransport.STDIO
    assert PLAYWRIGHT_SPEC.command == PLAYWRIGHT_COMMAND
    assert PLAYWRIGHT_SPEC.id.startswith("builtin:")
    assert PLAYWRIGHT_SPEC.workspace_id == "_builtin_"


def test_playwright_spec_env_is_empty() -> None:
    """空 env 保留 Playwright 的浏览器自动探测路径；不泄漏密钥。"""
    assert PLAYWRIGHT_SPEC.env == {}


def test_playwright_spec_default_routing_fe_web() -> None:
    assert PLAYWRIGHT_SPEC.is_default_for_target.get("FE_WEB") is True


def test_playwright_spec_pool_tuning() -> None:
    assert PLAYWRIGHT_SPEC.max_sessions == 2
    assert PLAYWRIGHT_SPEC.spawn_timeout_seconds == pytest.approx(30.0)


def test_playwright_spec_config_json_carries_catalog() -> None:
    cfg = PLAYWRIGHT_SPEC.config_json
    assert cfg.get("version_pin") == "@playwright/mcp@latest"
    declared = cfg.get("declared_tools")
    assert isinstance(declared, list)
    assert set(declared) == EXPECTED_TOOL_NAMES


def test_declared_tools_catalog() -> None:
    assert len(DECLARED_TOOLS) == len(EXPECTED_TOOL_NAMES)
    names = {t.name for t in DECLARED_TOOLS}
    assert names == EXPECTED_TOOL_NAMES
    for tool in DECLARED_TOOLS:
        assert isinstance(tool, McpToolSchema)
        assert tool.description != ""


def test_bootstrap_playwright_provider_rebinds_workspace() -> None:
    cfg = bootstrap_playwright_provider("ws-acme")
    assert isinstance(cfg, McpProviderConfig)
    assert cfg.workspace_id == "ws-acme"
    assert cfg.id == "builtin:playwright-mcp:ws-acme"
    # 其余字段必须是模板的干净克隆。
    assert cfg.name == PLAYWRIGHT_SPEC.name
    assert cfg.kind == PLAYWRIGHT_SPEC.kind
    assert cfg.transport is McpTransport.STDIO
    assert cfg.command == PLAYWRIGHT_COMMAND
    assert cfg.is_default_for_target == PLAYWRIGHT_SPEC.is_default_for_target
    assert cfg.max_sessions == PLAYWRIGHT_SPEC.max_sessions


def test_bootstrap_does_not_mutate_template() -> None:
    """``model_copy`` 必须产出一份全新配置；模板保持为规范源。"""
    original_workspace = PLAYWRIGHT_SPEC.workspace_id
    original_id = PLAYWRIGHT_SPEC.id
    _ = bootstrap_playwright_provider("ws-1")
    _ = bootstrap_playwright_provider("ws-2")
    assert PLAYWRIGHT_SPEC.workspace_id == original_workspace
    assert PLAYWRIGHT_SPEC.id == original_id


def test_bootstrap_rejects_blank_workspace() -> None:
    """``McpProviderConfig`` 对 ``workspace_id`` 强制 ``min_length=1``。"""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        bootstrap_playwright_provider("")


# ---------------------------------------------------------------------------
# 集成冒烟：真实 npx 子进程。除非 PLAYWRIGHT_MCP_REAL=1 否则跳过。
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.skipif(
    not os.getenv("PLAYWRIGHT_MCP_REAL"),
    reason="set PLAYWRIGHT_MCP_REAL=1 to exercise real npx subprocess",
)
async def test_playwright_real_subprocess_lists_tools() -> None:
    """拉起真实的 ``npx @playwright/mcp@latest`` 并列出其工具。

    首次 ``npx`` 安装需要 Node + 网络出口。这里不驱动真实
    浏览器 —— 只打开会话并确认服务器至少通告一个
    ``browser.*`` 工具，这就足以
    证明 stdio 线路是通的。

    """
    from divine_mcp.client import open_session

    cfg = bootstrap_playwright_provider("ws-integration")
    sess = await open_session(cfg)
    try:
        tools = await sess.list_tools()
    finally:
        await sess.cleanup()
    advertised = {t["name"] for t in tools}
    assert any(name.startswith("browser") for name in advertised), advertised
