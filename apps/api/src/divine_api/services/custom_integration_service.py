"""自定义集成适配器层（M9-3）。

定义了 :class:`CustomIntegrationAdapterBase` 协议，以及
Asana 与 ClickUp 的桩实现。

真实实现会调用厂商 REST API；这些桩只记录调用并返回
模拟数据，使插件契约在无外部依赖的情况下得到校验。

查找通过模块级 :data:`CUSTOM_INTEGRATION_ADAPTERS` 字典中的
:attr:`kind`（如 ``"asana"``、``"clickup"``）进行。

用法::

    from divine_api.services.custom_integration_service import (
        CUSTOM_INTEGRATION_ADAPTERS,
    )

    adapter = CUSTOM_INTEGRATION_ADAPTERS["asana"]
    url = await adapter.create_issue(
        defect_id="...", title="...", description="...", config={...}
    )
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

import structlog

log = structlog.get_logger(__name__)


@runtime_checkable
class CustomIntegrationAdapterBase(Protocol):
    """每个自定义集成适配器都必须满足的协议。

        适配器无状态：所有按调用的上下文（凭证、工作区、
        项目 ID 等）都经 ``config`` 传入。
    """

    kind: str

    async def create_issue(
        self,
        defect_id: str,
        title: str,
        description: str,
        config: dict[str, str],
    ) -> str:
        """在外部跟踪器中创建一个 issue。

                :param defect_id: Divine 缺陷 ID（用于交叉引用）。
                :param title: Issue 标题。
                :param description: Issue 正文 / 描述。
                :param config: 适配器专属配置（base_url、token、project 等）。
                :returns: 外部 issue URL。
        """
        ...

    async def update_status(
        self,
        external_id: str,
        status: str,
        config: dict[str, str],
    ) -> None:
        """更新一个已有外部 issue 的状态。

                :param external_id: 该 issue 在外部系统中的 ID。
                :param status: 新状态字符串（语义由适配器定义）。
                :param config: 适配器专属配置。
        """
        ...

    async def health_check(self, config: dict[str, str]) -> bool:
        """验证与外部系统的连通性。

                :returns: 系统可达且凭证有效时为 ``True``。
        """
        ...


class AsanaAdapter:
    """Asana 集成适配器桩（M9-3）。

        生产实现会使用 Asana REST API 的
        ``POST /tasks`` 创建 issue，用 ``PUT /tasks/{task_gid}``
        更新状态。
    """

    kind = "asana"

    async def create_issue(
        self,
        defect_id: str,
        title: str,
        description: str,
        config: dict[str, str],
    ) -> str:
        log.info(
            "asana_adapter.create_issue",
            defect_id=defect_id,
            title=title,
            stub=True,
        )
        project = config.get("project", "default-project")
        fake_gid = f"asana-{defect_id[:8]}"
        return f"https://app.asana.com/0/{project}/{fake_gid}"

    async def update_status(
        self,
        external_id: str,
        status: str,
        config: dict[str, str],
    ) -> None:
        log.info(
            "asana_adapter.update_status",
            external_id=external_id,
            status=status,
            stub=True,
        )

    async def health_check(self, config: dict[str, str]) -> bool:
        log.info("asana_adapter.health_check", stub=True)
        return True


class ClickUpAdapter:
    """ClickUp 集成适配器桩（M9-3）。

        生产实现会使用 ClickUp REST API 的
        ``POST /list/{list_id}/task`` 创建 issue，用
        ``PUT /task/{task_id}`` 更新状态。
    """

    kind = "clickup"

    async def create_issue(
        self,
        defect_id: str,
        title: str,
        description: str,
        config: dict[str, str],
    ) -> str:
        log.info(
            "clickup_adapter.create_issue",
            defect_id=defect_id,
            title=title,
            stub=True,
        )
        list_id = config.get("list_id", "default-list")
        fake_task_id = f"cu-{defect_id[:8]}"
        return f"https://app.clickup.com/t/{list_id}/{fake_task_id}"

    async def update_status(
        self,
        external_id: str,
        status: str,
        config: dict[str, str],
    ) -> None:
        log.info(
            "clickup_adapter.update_status",
            external_id=external_id,
            status=status,
            stub=True,
        )

    async def health_check(self, config: dict[str, str]) -> bool:
        log.info("clickup_adapter.health_check", stub=True)
        return True


# 模块级适配器映射——预填了随包提供的桩适配器，
# 以 :attr:`CustomIntegrationAdapterBase.kind` 为键。
CUSTOM_INTEGRATION_ADAPTERS: dict[str, CustomIntegrationAdapterBase] = {
    adapter.kind: adapter for adapter in (AsanaAdapter(), ClickUpAdapter())
}
