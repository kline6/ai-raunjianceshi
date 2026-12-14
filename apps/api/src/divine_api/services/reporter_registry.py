"""ReporterRegistry 单例（M9-2）。

每个 reporter 名持有一个实例。XRayReporter 与 QTestReporter
在 import 时预注册，使 API 路由无需额外接线
即可列举和分发它们。

用法::

    from divine_api.services.reporter_registry import reporter_registry

    names = reporter_registry.list_all()           # ["xray", "qtest"]
    reporter = reporter_registry.get("xray")       # XRayReporter 实例
"""

from __future__ import annotations

import structlog

from divine_api.services.reporter_service import (
    QTestReporter,
    ReporterBase,
    XRayReporter,
)

log = structlog.get_logger(__name__)


class ReporterRegistry:
    """:class:`ReporterBase` 实例的进程内注册表。"""

    def __init__(self) -> None:
        self._reporters: dict[str, ReporterBase] = {}

    def register(self, reporter: ReporterBase) -> None:
        """注册一个 reporter 实例。会覆盖同名的已有条目。"""
        self._reporters[reporter.name] = reporter
        log.debug("reporter_registry.registered", name=reporter.name)

    def get(self, name: str) -> ReporterBase:
        """返回 *name* 对应的 reporter。

                :raises KeyError: 当 *name* 下没有注册任何 reporter 时。
        """
        try:
            return self._reporters[name]
        except KeyError:
            raise KeyError(f"No reporter registered with name {name!r}") from None

    def list_all(self) -> list[str]:
        """返回已注册 reporter 名的排序列表。"""
        return sorted(self._reporters)


# 模块级单例——预填了随包的 reporter。
reporter_registry = ReporterRegistry()
reporter_registry.register(XRayReporter())
reporter_registry.register(QTestReporter())
