"""注册表 + 路由测试。

纯路由测试用 ``McpRegistry.register_builtin(...)``，从而避开
DB。DB 支撑的测试端到端演练 ``load_for_workspace``，它位于
db 测试夹具里，借用 ``packages/db/tests`` 的 ``session`` fixture。

"""

from __future__ import annotations

import pytest
from divine_mcp.errors import McpProviderUnavailable
from divine_mcp.models import McpProviderConfig, McpTransport
from divine_mcp.registry import McpRegistry
from divine_mcp.routing import resolve_provider
from divine_shared.domain.enums import TargetKind


def _registry_with_builtins(workspace_id: str = "ws-1") -> McpRegistry:
    reg = McpRegistry()
    reg.register_builtin(workspace_id)
    return reg


def test_registry_register_builtin_seeds_bundled_providers() -> None:
    reg = _registry_with_builtins()
    providers = {p.name for p in reg.list_for_workspace("ws-1")}
    # 原有 3 个（M1c）+ M2-10 新增 5 个 + 桌面端 4 个（M14）= 12。
    assert providers == {
        "api-http-mcp",
        "playwright-mcp",
        "postgres-mcp",
        "graphql-mcp",
        "mysql-mcp",
        "mongo-mcp",
        "kubernetes-mcp",
        "grpc-mcp",
        "computer-use-mcp",
        "electron-mcp",
        "slint-mcp",
        "tauri-mcp",
    }


def test_routing_fe_desktop_explicit_tauri_wins() -> None:
    """FE_DESKTOP 的默认值在别处，所以 Tauri 套件按步骤钉定服务商
    —— 与 Slint 套件同一做法。"""
    reg = _registry_with_builtins()
    cfg = resolve_provider(
        reg, workspace_id="ws-1", target_kind=TargetKind.FE_DESKTOP, explicit="tauri-mcp"
    )
    assert cfg.name == "tauri-mcp"


def test_tauri_provider_is_bundled_in_process() -> None:
    """进程内而非 stdio：WebDriver 服务器就在被测应用内部，
    所以没有外部二进制需要安装或钉定。"""
    reg = _registry_with_builtins()
    spec = reg.get("ws-1", "tauri-mcp")
    assert spec.transport is McpTransport.IN_PROCESS
    assert spec.endpoint == "in-process://tauri"


def test_registry_get_reattributes_workspace_id() -> None:
    reg = _registry_with_builtins("ws-42")
    spec = reg.get("ws-42", "playwright-mcp")
    assert spec.workspace_id == "ws-42"
    assert spec.transport is McpTransport.STDIO


def test_registry_get_missing_raises() -> None:
    reg = _registry_with_builtins()
    with pytest.raises(McpProviderUnavailable):
        reg.get("ws-1", "nonexistent-mcp")


def test_registry_get_unloaded_workspace_raises() -> None:
    reg = McpRegistry()
    with pytest.raises(McpProviderUnavailable):
        reg.get("ws-none", "api-http-mcp")


def test_routing_be_rest_default_to_api_http() -> None:
    reg = _registry_with_builtins()
    cfg = resolve_provider(reg, workspace_id="ws-1", target_kind=TargetKind.BE_REST, explicit=None)
    assert cfg.name == "api-http-mcp"


def test_routing_fe_web_default_to_playwright() -> None:
    reg = _registry_with_builtins()
    cfg = resolve_provider(reg, workspace_id="ws-1", target_kind=TargetKind.FE_WEB, explicit=None)
    assert cfg.name == "playwright-mcp"


def test_routing_data_default_to_postgres() -> None:
    reg = _registry_with_builtins()
    cfg = resolve_provider(reg, workspace_id="ws-1", target_kind=TargetKind.DATA, explicit=None)
    assert cfg.name == "postgres-mcp"


def test_routing_fe_desktop_default_to_computer_use() -> None:
    """M14：FE_DESKTOP 默认路由到屏幕级默认服务商。"""
    reg = _registry_with_builtins()
    cfg = resolve_provider(
        reg, workspace_id="ws-1", target_kind=TargetKind.FE_DESKTOP, explicit=None
    )
    assert cfg.name == "computer-use-mcp"


def test_routing_fe_desktop_explicit_slint_wins() -> None:
    """显式的结构化服务商（slint）胜过屏幕级默认值。"""
    reg = _registry_with_builtins()
    cfg = resolve_provider(
        reg, workspace_id="ws-1", target_kind=TargetKind.FE_DESKTOP, explicit="slint-mcp"
    )
    assert cfg.name == "slint-mcp"


def _desktop_config(name: str) -> McpProviderConfig:
    reg = _registry_with_builtins()
    providers = {p.name: p for p in reg.list_for_workspace("ws-1")}
    cfg = providers[name]
    assert cfg.kind == "desktop"
    return cfg


def test_external_desktop_providers_resolve_their_binary_at_runtime() -> None:
    """computer-use 与 electron 是镜像**不**分发的 stdio 二进制 ——
    它们在运行时经 command_pin 解析，`command` 只是提示。"""
    for name in ("computer-use-mcp", "electron-mcp"):
        cfg = _desktop_config(name)
        assert cfg.transport is McpTransport.STDIO
        assert cfg.command == [name]


def test_slint_provider_is_bundled_in_process() -> None:
    """slint-mcp 是例外：Slint 把 MCP 服务器放在被测应用内部，
    所以没有外部二进制需要安装或钉定。"""
    cfg = _desktop_config("slint-mcp")
    assert cfg.transport is McpTransport.IN_PROCESS
    assert cfg.command == []
    assert cfg.endpoint == "in-process://slint"


def test_desktop_provider_configs_expose_core_tools() -> None:
    """每个服务商的 config_json 通告其带命名空间的工具目录。"""
    prefixes = {
        "computer-use-mcp": "desktop.",
        "electron-mcp": "electron.",
        "slint-mcp": "slint.",
    }
    for name, prefix in prefixes.items():
        cfg = _desktop_config(name)
        tools = cfg.config_json.get("tools", [])
        assert tools, f"{name} should advertise a tool catalog"
        assert any(t.startswith(prefix) for t in tools)
        # 结构化驱动（electron/slint）会启动应用；computer-use 是
        # 屏幕级兜底，所以它没有 launch 步骤。
        if name != "computer-use-mcp":
            assert any(t.endswith(".launch") for t in tools)


def test_computer_use_is_default_for_desktop_target() -> None:
    reg = _registry_with_builtins()
    providers = {p.name: p for p in reg.list_for_workspace("ws-1")}
    assert providers["computer-use-mcp"].is_default_for_target.get("FE_DESKTOP") is True


def test_routing_explicit_provider_wins() -> None:
    reg = _registry_with_builtins()
    cfg = resolve_provider(
        reg,
        workspace_id="ws-1",
        target_kind=TargetKind.FE_WEB,
        explicit="api-http-mcp",
    )
    # FE_WEB 默认本是 playwright-mcp，但显式指定强制用 api-http。
    assert cfg.name == "api-http-mcp"


def test_routing_workspace_override_wins_over_default() -> None:
    reg = _registry_with_builtins()
    overrides = {"BE_REST": {"primary": "postgres-mcp"}}
    cfg = resolve_provider(
        reg,
        workspace_id="ws-1",
        target_kind=TargetKind.BE_REST,
        explicit=None,
        overrides=overrides,
    )
    assert cfg.name == "postgres-mcp"


def test_routing_override_falls_back_when_primary_missing() -> None:
    reg = _registry_with_builtins()
    overrides = {"BE_REST": {"primary": "missing-mcp", "fallback": "api-http-mcp"}}
    cfg = resolve_provider(
        reg,
        workspace_id="ws-1",
        target_kind=TargetKind.BE_REST,
        explicit=None,
        overrides=overrides,
    )
    assert cfg.name == "api-http-mcp"


def test_routing_override_raises_when_no_fallback() -> None:
    reg = _registry_with_builtins()
    overrides = {"BE_REST": {"primary": "missing-mcp"}}
    with pytest.raises(McpProviderUnavailable):
        resolve_provider(
            reg,
            workspace_id="ws-1",
            target_kind=TargetKind.BE_REST,
            explicit=None,
            overrides=overrides,
        )


def test_routing_custom_target_without_explicit_raises() -> None:
    reg = _registry_with_builtins()
    with pytest.raises(McpProviderUnavailable):
        resolve_provider(
            reg,
            workspace_id="ws-1",
            target_kind=TargetKind.CUSTOM,
            explicit=None,
        )


def test_routing_explicit_unknown_raises() -> None:
    reg = _registry_with_builtins()
    with pytest.raises(McpProviderUnavailable):
        resolve_provider(
            reg,
            workspace_id="ws-1",
            target_kind=TargetKind.BE_REST,
            explicit="missing-mcp",
        )


def test_routing_falls_back_to_default_when_override_rule_lacks_primary() -> None:
    reg = _registry_with_builtins()
    overrides = {"BE_REST": {"primary": None}}
    cfg = resolve_provider(
        reg,
        workspace_id="ws-1",
        target_kind=TargetKind.BE_REST,
        explicit=None,
        overrides=overrides,
    )
    assert cfg.name == "api-http-mcp"


def test_row_to_config_maps_db_columns_and_overrides() -> None:
    """``_row_to_config`` 从 ``config_json`` 里提取池旋钮，并
    处理纯字符串传输（DB ENUM 经 ``.value`` 透传）。"""
    from types import SimpleNamespace

    from divine_mcp.registry import _row_to_config

    row = SimpleNamespace(
        id="cuid-xyz",
        workspace_id="ws-9",
        name="vendor-http",
        kind="http",
        transport="sse",  # 裸字符串（DB ENUM 转小写）
        endpoint="https://example.test/sse",
        config_json={
            "max_sessions": 8,
            "idle_ttl_seconds": 30,
            "spawn_timeout_seconds": 5.0,
            "call_timeout_seconds": 12.5,
            "headers": {"x-api-key": "sentinel"},
            "command": [],
            "env": {},
        },
        is_default_for_target={"BE_REST": True, "BE_GRAPHQL": False},
    )
    cfg = _row_to_config(row)  # type: ignore[arg-type]
    assert cfg.id == "cuid-xyz"
    assert cfg.workspace_id == "ws-9"
    assert cfg.transport is McpTransport.SSE
    assert cfg.max_sessions == 8
    assert cfg.idle_ttl_seconds == 30
    assert cfg.spawn_timeout_seconds == pytest.approx(5.0)
    assert cfg.call_timeout_seconds == pytest.approx(12.5)
    assert cfg.is_default_for_target == {"BE_REST": True, "BE_GRAPHQL": False}
    # config_json 透传会丢掉已消费的键（command / env）。
    assert "headers" in cfg.config_json
    assert "command" not in cfg.config_json


def test_routing_falls_back_when_default_primary_missing() -> None:
    """若工作区目录丢掉了默认主服务商，而备用被
    硬编码（目前没有），我们仍然抛出 —— 覆盖这条断言：
    解析器不会悄悄误路由到字典里恰好排第一的
    那个服务商。"""
    reg = McpRegistry()
    # 注册一个**不含** BE_REST 默认项（api-http-mcp）的工作区目录。
    reg._by_workspace["ws-empty"] = {
        "playwright-mcp": McpProviderConfig(
            id="builtin:playwright-mcp",
            workspace_id="ws-empty",
            name="playwright-mcp",
            kind="browser",
            transport=McpTransport.STDIO,
            command=["true"],
        )
    }
    with pytest.raises(McpProviderUnavailable):
        resolve_provider(
            reg,
            workspace_id="ws-empty",
            target_kind=TargetKind.BE_REST,
            explicit=None,
        )
