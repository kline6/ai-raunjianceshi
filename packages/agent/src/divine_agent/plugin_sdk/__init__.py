"""divine_agent.plugin_sdk —— M8 自定义代理插件 SDK。

公开接口::

    from divine_agent.plugin_sdk import AgentPluginBase, AgentPluginSpec
    from divine_agent.plugin_sdk import PLUGIN_REGISTRY, discover_plugins

其余符号均为内部。
"""

from divine_agent.plugin_sdk.base import AgentPluginBase, AgentPluginSpec
from divine_agent.plugin_sdk.loader import ENTRY_POINT_GROUP, discover_plugins
from divine_agent.plugin_sdk.registry import PLUGIN_REGISTRY

__all__ = [
    "ENTRY_POINT_GROUP",
    "PLUGIN_REGISTRY",
    "AgentPluginBase",
    "AgentPluginSpec",
    "discover_plugins",
]
