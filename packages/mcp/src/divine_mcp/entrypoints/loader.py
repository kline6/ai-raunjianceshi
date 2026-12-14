"""通过 importlib.metadata entry_points 发现自定义 MCP 服务商（M9-1）。

第三方包在 ``divine.mcp_providers`` entry_points 组下注册服务商。
:func:`discover_custom_mcp_providers` 遍历该组，逐个导入类，
校验它继承 :class:`CustomMcpProviderBase` 且
携带 :class:`CustomMcpSpec`，然后返回收集到的列表。

单个入口点的错误会被记录并跳过 —— 一个坏插件
不得阻止应用其余部分启动。

"""

from __future__ import annotations

import importlib
import importlib.metadata

import structlog

from divine_mcp.entrypoints.base import CustomMcpProviderBase, CustomMcpSpec

log = structlog.get_logger(__name__)

ENTRY_POINTS_GROUP = "divine.mcp_providers"


def discover_custom_mcp_providers() -> list[type[CustomMcpProviderBase]]:
    """返回所有通过 entry_points 注册的合法自定义 MCP 服务商类。

    遍历 ``divine.mcp_providers`` entry_points，加载每个目标类，
    并校验：

    * 该类是 :class:`CustomMcpProviderBase` 的子类。
    * 它带类级 ``spec`` 属性，且是
      :class:`CustomMcpSpec` 实例。

    非法或无法加载的入口点会被跳过，并记一条警告日志。

    :returns: 合法服务商*类*列表（而非实例）。

    """
    eps = importlib.metadata.entry_points(group=ENTRY_POINTS_GROUP)
    discovered: list[type[CustomMcpProviderBase]] = []

    for ep in eps:
        try:
            cls = ep.load()
        except Exception as exc:
            log.warning(
                "mcp.entrypoint.load_failed",
                entry_point=ep.name,
                value=ep.value,
                error=str(exc),
            )
            continue

        if not (isinstance(cls, type) and issubclass(cls, CustomMcpProviderBase)):
            log.warning(
                "mcp.entrypoint.not_subclass",
                entry_point=ep.name,
                cls=repr(cls),
            )
            continue

        spec = getattr(cls, "spec", None)
        if not isinstance(spec, CustomMcpSpec):
            log.warning(
                "mcp.entrypoint.missing_spec",
                entry_point=ep.name,
                cls=cls.__qualname__,
            )
            continue

        log.info(
            "mcp.entrypoint.discovered",
            entry_point=ep.name,
            provider=spec.name,
            version=spec.version,
        )
        discovered.append(cls)

    return discovered


def _import_class(dotted_path: str) -> type[object]:
    """从点号模块路径（``module.path:ClassName``）导入一个类。

    内部使用，也供测试在不经 entry_points 注册表的情况下
    加载服务商。

    """
    if ":" not in dotted_path:
        raise ValueError(f"Expected 'module.path:ClassName', got {dotted_path!r}")
    module_path, class_name = dotted_path.rsplit(":", 1)
    module = importlib.import_module(module_path)
    cls: type[object] = getattr(module, class_name)
    return cls
