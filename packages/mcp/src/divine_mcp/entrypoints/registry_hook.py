"""把发现的自定义 MCP 服务商注入 McpRegistry（M9-1）。

:func:`register_discovered_providers` 在进程启动时调用一次
（在 API lifespan 或 runner 引导里），加载所有 entry_point
服务商，并在哨兵工作区 ``_custom_ep_`` 下让每个工作区
都能看到它们。

自定义入口点服务商使用 ``in_process`` 传输 —— 它们经
:meth:`CustomMcpProviderBase.invoke` 被直接调用（而非经 stdio/http）。
注册表持有一个合成的 :class:`McpProviderConfig`，
于是路由与健康检查代码可以把它们
与内置服务商一视同仁。

"""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

from divine_mcp.entrypoints.loader import discover_custom_mcp_providers
from divine_mcp.models import McpProviderConfig, McpTransport

if TYPE_CHECKING:
    from divine_mcp.registry import McpRegistry

log = structlog.get_logger(__name__)

# 用于在注册表里存放入口点服务商的哨兵工作区 ID。
# 按工作区加载时，registry_hook 会在数据库行覆盖之前先注入它们。
_EP_WORKSPACE = "_custom_ep_"


def register_discovered_providers(registry: McpRegistry) -> int:
    """发现 entry_point 服务商并注册到 *registry*。

    在哨兵工作区 ``_custom_ep_`` 下创建 transport 为 ``in_process`` 的
    合成 :class:`McpProviderConfig` 条目，于是 invoker
    能按名字查找它们。

    :param registry: 要修改的活 :class:`McpRegistry` 实例。
    :returns: 成功注册的服务商数量。

    """
    classes = discover_custom_mcp_providers()
    if not classes:
        log.info("mcp.registry_hook.no_custom_providers")
        return 0

    # 确保哨兵工作区分桶存在。
    if _EP_WORKSPACE not in registry._by_workspace:
        registry._by_workspace[_EP_WORKSPACE] = {}

    registered = 0
    for cls in classes:
        spec = cls.spec
        config = McpProviderConfig(
            id=f"ep:{spec.name}",
            workspace_id=_EP_WORKSPACE,
            name=spec.name,
            kind="custom_ep",
            transport=McpTransport.IN_PROCESS,
            endpoint=spec.base_url or "",
            command=spec.command or [],
            max_sessions=1,
            idle_ttl_seconds=0,
            spawn_timeout_seconds=10.0,
            call_timeout_seconds=30.0,
        )
        registry._by_workspace[_EP_WORKSPACE][spec.name] = config
        log.info(
            "mcp.registry_hook.registered",
            provider=spec.name,
            version=spec.version,
            transport=spec.transport,
        )
        registered += 1

    return registered
