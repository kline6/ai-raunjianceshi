"""target_kind -> 服务商路由，带工作区覆盖。

路由是三重查找：

1. 步骤上显式的 ``mcp_provider`` 优先（用户钉定了服务商）。
2. 其次是工作区覆盖（``workspace_capabilities.features_json.routing_overrides``）
   ：管理员可以为某个工作区把 BE_REST 钉到 ``vendor-x-http``，而
   不动内置默认值。
3. 下面的内置默认映射解析主服务商；若该工作区缺主服务商且配置了
   备用，则用备用。两者皆缺则抛 :class:`McpProviderUnavailable`。

覆盖格式::

{"BE_REST": {"primary": "vendor-x-http", "fallback": "api-http-mcp"}}

``primary`` 与 ``fallback`` 都是服务商名（对应
``McpProviderConfig.name``），而不是 id —— 管理员在 UI 上从工作区的
已知服务商里选。

"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import structlog
from divine_shared.domain.enums import TargetKind

from divine_mcp.errors import McpProviderUnavailable

if TYPE_CHECKING:
    from divine_mcp.models import McpProviderConfig
    from divine_mcp.registry import McpRegistry

log = structlog.get_logger(__name__)


# 每个 target_kind 的默认路由：``(primary, fallback)``。没有有意义的
# 次选时 ``fallback`` 可以是 ``None``。
DEFAULT_ROUTING: dict[TargetKind, tuple[str, str | None]] = {
    TargetKind.BE_REST: ("api-http-mcp", None),
    # M2-10：内置 graphql-mcp / grpc-mcp。GraphQL 对简单的 POST 流程回退到
    # 裸 HTTP 内置项；gRPC 没有 HTTP 形状的备用项。
    TargetKind.BE_GRAPHQL: ("graphql-mcp", "api-http-mcp"),
    TargetKind.BE_GRPC: ("grpc-mcp", None),
    TargetKind.FE_WEB: ("playwright-mcp", None),
    # appium-mcp 稍后随 M12 交付 —— 在那之前 FE_MOBILE 回退到 playwright。
    TargetKind.FE_MOBILE: ("playwright-mcp", None),
    # M14：桌面端默认是通用的 computer-use-mcp（屏幕控制）。
    # slint-mcp / electron-mcp 需要按步骤显式钉定（或经工作区覆盖），
    # 因为它们面向特定的应用运行时。
    TargetKind.FE_DESKTOP: ("computer-use-mcp", None),
    TargetKind.DATA: ("postgres-mcp", None),
    # M2-10：为 INFRA 断言内置 kubernetes-mcp。
    TargetKind.INFRA: ("kubernetes-mcp", None),
    TargetKind.CUSTOM: ("", None),
}


def _resolve_override(
    registry: McpRegistry,
    workspace_id: str,
    target_kind: TargetKind,
    overrides: dict[str, Any] | None,
) -> McpProviderConfig | None:
    """若存在针对 ``target_kind`` 的工作区覆盖规则，则应用它。

    返回解析出的主服务商；主服务商缺失时返回其备用；
    没有可应用的覆盖时返回 ``None``。

    """
    if not overrides:
        return None
    rule = overrides.get(target_kind.value)
    if not isinstance(rule, dict):
        return None
    primary = rule.get("primary")
    if not primary:
        return None
    try:
        return registry.get(workspace_id, str(primary))
    except McpProviderUnavailable:
        fallback = rule.get("fallback")
        if fallback:
            return registry.get(workspace_id, str(fallback))
        raise


def resolve_provider(
    registry: McpRegistry,
    *,
    workspace_id: str,
    target_kind: TargetKind,
    explicit: str | None,
    overrides: dict[str, Any] | None = None,
) -> McpProviderConfig:
    """解析该步骤应由哪个服务商来服务。

    顺序：显式 -> 工作区覆盖 -> 内置默认（主，备用）。

    Raises:
        McpProviderUnavailable: 所有选项都耗尽（或 CUSTOM target_kind
            且没有显式服务商）。

    """
    if explicit:
        return registry.get(workspace_id, explicit)

    override_provider = _resolve_override(registry, workspace_id, target_kind, overrides)
    if override_provider is not None:
        return override_provider

    primary, fallback = DEFAULT_ROUTING.get(target_kind, ("", None))
    if not primary:
        raise McpProviderUnavailable(f"no default routing for target_kind {target_kind.value}")
    try:
        return registry.get(workspace_id, primary)
    except McpProviderUnavailable:
        if fallback:
            return registry.get(workspace_id, fallback)
        raise
