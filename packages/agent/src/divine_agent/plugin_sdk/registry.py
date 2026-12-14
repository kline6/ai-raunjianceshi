"""已加载代理插件的进程内注册表（M8-3）。

在应用启动时通过调用 :func:`discover_plugins`，再对每个发现的类调用
:meth:`PluginRegistry.register` 来填充。模块级的单例
:data:`PLUGIN_REGISTRY` 是权威查找点。

Usage::

    from divine_agent.plugin_sdk.registry import PLUGIN_REGISTRY

    cls = PLUGIN_REGISTRY.get("security-agent")
    if cls is not None:
        instance = cls()
"""

from __future__ import annotations

import logging

from divine_agent.plugin_sdk.base import AgentPluginBase, AgentPluginSpec

_log = logging.getLogger(__name__)


class PluginRegistry:
    """进程内线程安全注册表，映射插件名 → 插件类。

    重复注册（相同 ``spec.name``）会替换前一条并
    发一条警告 —— 这让可重载环境（测试套件、热重载）
    无需重启进程即可更新插件。
    """

    def __init__(self) -> None:
        self._plugins: dict[str, type[AgentPluginBase]] = {}

    def register(self, plugin_cls: type[AgentPluginBase]) -> None:
        """注册一个插件类。

        ``plugin_cls`` 缺少合法 ``spec`` 属性时抛 :class:`TypeError`。
        会覆盖任何之前注册的同名插件
        （并记一条警告）。
        """
        if not hasattr(plugin_cls, "spec") or not isinstance(plugin_cls.spec, AgentPluginSpec):
            raise TypeError(
                f"Plugin class {plugin_cls!r} must have a class-level "
                f"'spec: AgentPluginSpec' attribute"
            )
        name = plugin_cls.spec.name
        if name in self._plugins:
            _log.warning(
                "PluginRegistry: replacing existing plugin %r with %r",
                name,
                plugin_cls.__qualname__,
            )
        self._plugins[name] = plugin_cls
        _log.debug("PluginRegistry: registered plugin %r", name)

    def get(self, name: str) -> type[AgentPluginBase] | None:
        """返回 ``name`` 对应的插件类；未注册则返回 ``None``。"""
        return self._plugins.get(name)

    def list_all(self) -> list[AgentPluginSpec]:
        """返回所有已注册插件的 spec，按名称排序。"""
        return [cls.spec for cls in sorted(self._plugins.values(), key=lambda c: c.spec.name)]

    def unregister(self, name: str) -> bool:
        """从注册表移除插件 ``name``。仅当它存在时返回 ``True``。"""
        existed = name in self._plugins
        self._plugins.pop(name, None)
        return existed

    def clear(self) -> None:
        """移除所有已注册插件（测试中用于隔离）。"""
        self._plugins.clear()

    def __len__(self) -> int:
        return len(self._plugins)

    def __contains__(self, name: object) -> bool:
        return name in self._plugins


# 模块级单例，在应用启动时填充。
PLUGIN_REGISTRY = PluginRegistry()
