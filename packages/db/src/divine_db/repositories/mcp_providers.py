"""McpProvider 仓储。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import select
from divine_db.models.mcp_provider import McpProvider
from divine_db.repositories.base import AsyncRepository
from divine_shared.domain.enums import McpTransport

if TYPE_CHECKING:
    from collections.abc import Sequence


class McpProviderCreate(BaseModel):
    workspace_id: str
    name: str
    kind: str
    endpoint: str
    transport: McpTransport
    config_json: dict[str, object] | None = None
    secrets_json_encrypted: str | None = None
    is_default_for_target: dict[str, object] | None = None


class McpProviderUpdate(BaseModel):
    name: str | None = None
    kind: str | None = None
    endpoint: str | None = None
    transport: McpTransport | None = None
    config_json: dict[str, object] | None = None
    secrets_json_encrypted: str | None = None
    is_default_for_target: dict[str, object] | None = None
    health_status: str | None = None


class McpProviderRepo(AsyncRepository[McpProvider, McpProviderCreate, McpProviderUpdate]):
    model = McpProvider

    async def list_by_workspace(self, workspace_id: str) -> Sequence[McpProvider]:
        stmt = (
            select(McpProvider)
            .where(McpProvider.workspace_id == workspace_id)
            .order_by(McpProvider.created_at.desc(), McpProvider.id.desc())
        )
        return (await self.session.scalars(stmt)).all()

    async def list_unhealthy_by_workspace(
        self, workspace_id: str, *, limit: int = 10
    ) -> Sequence[McpProvider]:
        """当前上报 ``down`` 的工作区注册服务商，供
        Inbox 的 ``MCP_HEALTH`` 卡片使用。内置/全局服务商（``workspace_id``
        为 NULL）被排除 —— 它们不归本工作区修。"""
        stmt = (
            select(McpProvider)
            .where(McpProvider.workspace_id == workspace_id, McpProvider.health_status == "down")
            .order_by(McpProvider.last_health_at.desc().nulls_last())
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all()

    async def get_by_name(self, workspace_id: str, name: str) -> McpProvider | None:
        stmt = select(McpProvider).where(
            McpProvider.workspace_id == workspace_id, McpProvider.name == name
        )
        result: McpProvider | None = await self.session.scalar(stmt)
        return result

    async def delete(self, id: str) -> bool:
        """按 id 硬删除服务商行（``mcp_providers`` 没有软删除）。

        ``after_flush`` 审计监听器会记录这次删除。没有匹配行时
        返回 ``False``。

        """
        row = await self.get_by_id(id)
        if row is None:
            return False
        await self.session.delete(row)
        await self.session.flush()
        return True
