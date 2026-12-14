"""通过 Python entry point 发现插件（M8-3）。

扫描已安装的包，查找 ``divine.plugins`` entry-point 组。每个
entry point 的值必须是指向 :class:`AgentPluginBase` 子类的点分路径。
格式错误的条目会记一条 ``logging.warning`` 后跳过。

Usage::

    from divine_agent.plugin_sdk.loader import discover_plugins
    from divine_agent.plugin_sdk.registry import PLUGIN_REGISTRY

    for cls in discover_plugins():
        PLUGIN_REGISTRY.register(cls)
"""

from __future__ import annotations

import importlib
import logging
from importlib.metadata import entry_points

from divine_agent.plugin_sdk.base import AgentPluginBase

ENTRY_POINT_GROUP = "divine.plugins"

_log = logging.getLogger(__name__)


def discover_plugins() -> list[type[AgentPluginBase]]:
    """扫描已安装的包，查找 ``divine.plugins`` entry points。

    每个 entry point 的值都是指向
    :class:`~divine_agent.plugin_sdk.base.AgentPluginBase` 子类的点分导入路径，
    例如 ``my_package.agents:MyAgent``。

    返回成功加载的插件类列表。无法导入、不是 :class:`AgentPluginBase` 子类，
    或缺少合法 ``spec`` 属性的条目会被跳过
    并记一条警告。
    """
    discovered: list[type[AgentPluginBase]] = []

    eps = entry_points(group=ENTRY_POINT_GROUP)
    for ep in eps:
        try:
            obj = ep.load()
        except Exception as exc:
            _log.warning(
                "divine.plugins: failed to load entry point %r from %r — %s",
                ep.name,
                ep.value,
                exc,
            )
            continue

        if not (isinstance(obj, type) and issubclass(obj, AgentPluginBase)):
            _log.warning(
                "divine.plugins: entry point %r → %r is not an AgentPluginBase subclass; skipping",
                ep.name,
                obj,
            )
            continue

        if not hasattr(obj, "spec"):
            _log.warning(
                "divine.plugins: plugin class %r has no 'spec' attribute; skipping",
                obj.__qualname__,
            )
            continue

        from divine_agent.plugin_sdk.base import AgentPluginSpec

        if not isinstance(obj.spec, AgentPluginSpec):
            _log.warning(
                "divine.plugins: plugin class %r has 'spec' that is not AgentPluginSpec; skipping",
                obj.__qualname__,
            )
            continue

        discovered.append(obj)
        _log.info(
            "divine.plugins: discovered plugin %r v%s from %r",
            obj.spec.name,
            obj.spec.version,
            ep.value,
        )

    return discovered


def load_plugin_from_dotted_path(dotted_path: str) -> type[AgentPluginBase] | None:
    """从点分路径（``module:ClassName`` 或 ``module.ClassName``）导入插件类。

    供服务层加载未以 entry point 形式安装的工作区注册插件
    （例如从存储的 YAML 定义加载）。

    任何导入 / 校验失败都返回 ``None``，并先记一条警告。
    """
    try:
        if ":" in dotted_path:
            module_path, cls_name = dotted_path.rsplit(":", 1)
        else:
            module_path, cls_name = dotted_path.rsplit(".", 1)
        module = importlib.import_module(module_path)
        obj = getattr(module, cls_name)
    except Exception as exc:
        _log.warning("divine.plugins: failed to import %r — %s", dotted_path, exc)
        return None

    if not (isinstance(obj, type) and issubclass(obj, AgentPluginBase)):
        _log.warning("divine.plugins: %r is not an AgentPluginBase subclass", dotted_path)
        return None

    return obj
