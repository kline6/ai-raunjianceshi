"""适配器注册表——把 :class:`IntegrationKind` 映射到具体适配器。

进程级唯一的 :class:`AdapterRegistry` 在 FastAPI ``lifespan``（``apps/api/src/divine_api/main.py``）中构建，并挂在 ``app.state.adapter_registry`` 上。PR-12..15 各自只加一行 ``adapter_registry.register(...)`` 注册自己的具体适配器；契约测试（``apps/api/tests/test_adapter_registry.py``）遍历注册表，确认每个已注册适配器都满足 :class:`IssueTrackerAdapter`。

注册表刻意保持最小——没有 DI 图，没有懒加载。M1d-19 的 ``IntegrationService.sync_external`` 每个请求经 :meth:`AdapterRegistry.get` 查一次适配器，然后直接调用。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import httpx
    from divine_db.models.integration import Integration
    from divine_shared.domain.enums import IntegrationKind

    from divine_api.integrations.base import IssueTrackerAdapter, NotifierAdapter

logger = logging.getLogger(__name__)


class AdapterNotRegistered(KeyError):
    """请求的 :class:`IntegrationKind` 没有注册任何适配器。

    由 :meth:`AdapterRegistry.get` 抛出。``IntegrationService.sync_external`` 捕获后转换成带 ``INTEGRATION_KIND_UNSUPPORTED`` 代码的 400——该对外信封把缺失的适配器显式讲清楚（例如「只配了 Slack 的工作区，在一个没有编译进 LinearAdapter 的 Linear 集成上调用 sync_external」）。

    继承 :class:`KeyError`，使已有在 ``registry.get`` 上 ``except KeyError`` 的调用方继续可用。
    """


class AdapterRegistry:
    """进程内的 :class:`IntegrationKind` → :class:`IssueTrackerAdapter` 映射。

    非线程安全——注册发生在同步的 lifespan 启动钩子内、事件循环开始接受请求之前，因此此后所有读取天然并发安全。

    重复注册只记一条警告并**替换**前一个适配器（不抛异常）。这个有意选择让测试可以按用例新建 ``MockAdapter``，无需先注销 lifespan 装上的生产实例。生产代码路径从不在运行时重新注册，因此这条警告已足够作为信号。
    """

    def __init__(self) -> None:
        self._by_kind: dict[IntegrationKind, IssueTrackerAdapter] = {}

    def register(self, adapter: IssueTrackerAdapter) -> None:
        """按 ``adapter`` 自己声明的 :attr:`IssueTrackerAdapter.kind` 注册它。

        替换该 kind 之前的注册并记一条警告日志，使测试夹具错误造成的重复注册仍然可见。
        """
        kind = adapter.kind
        if kind in self._by_kind:
            logger.warning(
                "adapter_registry.replace",
                extra={
                    "kind": kind.value,
                    "existing": type(self._by_kind[kind]).__name__,
                    "new": type(adapter).__name__,
                },
            )
        self._by_kind[kind] = adapter

    def get(self, kind: IntegrationKind) -> IssueTrackerAdapter:
        """返回 ``kind`` 注册的适配器，否则抛 :class:`AdapterNotRegistered`。"""
        try:
            return self._by_kind[kind]
        except KeyError as exc:
            raise AdapterNotRegistered(kind.value) from exc

    def list_kinds(self) -> list[IntegrationKind]:
        """所有已注册 :class:`IntegrationKind` 的快照。

        供契约测试对当前已注册的每个具体适配器做参数化（M1d-11 刚构建时为零，PR-12 之后为一个，依此类推）。
        """
        return list(self._by_kind.keys())

    def __contains__(self, kind: object) -> bool:
        """``kind in registry`` 的简写，免去 :meth:`AdapterRegistry.get` 的 try/except。"""
        return kind in self._by_kind

    def __len__(self) -> int:
        """当前已注册适配器数量（M1d-11 为 0，PR-12 之后 ≥1）。"""
        return len(self._by_kind)


# 进程级单例。测试不要直接改它——而是在测试夹具里
# 新建一个 ``AdapterRegistry()`` 并挂到 ``app.state``。
# :mod:`divine_api.main` 的 lifespan 启动时总会用该单例
# 覆盖 ``app.state.adapter_registry``，使生产代码始终
# 持有唯一的规范实例。
adapter_registry = AdapterRegistry()


# ---------------------------------------------------------------------------
# 通知器工厂（M1d-15）
# ---------------------------------------------------------------------------

# 为一个 :class:`Integration` 记录构建 :class:`NotifierAdapter` 的可调用对象。
# 通知器适配器（目前是 Slack）按记录逐个构造，因为每条
# 记录都有自己的密钥（webhook URL）与配置，所以下面的映射
# 存的是工厂而不是单例实例。
NotifierFactory = Callable[["Integration", "httpx.AsyncClient"], "NotifierAdapter"]


class NotifierFactoryNotRegistered(KeyError):
    """请求的 :class:`IntegrationKind` 没有注册通知器工厂。"""


# 进程级的 :class:`IntegrationKind` → 工厂映射。:mod:`divine_api.main`
# 的 lifespan 注册 Slack 工厂（目前唯一的通知器类型），
# 并把同一字典挂到 ``app.state``，使请求处理函数与
# ARQ 任务都通过同一映射解析适配器。
notifier_factories: dict[IntegrationKind, NotifierFactory] = {}


def get_notifier_factory(kind: IntegrationKind) -> NotifierFactory:
    """返回 ``kind`` 对应的工厂，否则抛 :class:`NotifierFactoryNotRegistered`。"""
    try:
        return notifier_factories[kind]
    except KeyError as exc:
        raise NotifierFactoryNotRegistered(kind.value) from exc
