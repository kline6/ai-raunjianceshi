"""AgentDefinitionRepo —— 工作区 agent 插件定义的 CRUD 仓储（M8）。

遵循本仓库的仓储模式（AsyncRepository 基类 + 领域辅助方法）。
所有查询都按工作区作用域，并遵守 ``is_active`` 软删除标记。

"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import select
from divine_db.models.agent_definition import AgentDefinition
from divine_db.repositories.base import AsyncRepository

if TYPE_CHECKING:
    from collections.abc import Sequence


class AgentDefinitionCreate(BaseModel):
    """插入新 agent 定义行的 DTO。"""

    workspace_id: str
    name: str
    spec_yaml: str
    spec_version: str
    created_by: str | None = None


class AgentDefinitionUpdate(BaseModel):
    """更新 spec 字段的 DTO（全部可选）。"""

    spec_yaml: str | None = None
    spec_version: str | None = None


class AgentDefinitionRepo(
    AsyncRepository[AgentDefinition, AgentDefinitionCreate, AgentDefinitionUpdate]
):
    """:class:`~divine_db.models.agent_definition.AgentDefinition` 的异步 CRUD 仓储。"""

    model = AgentDefinition

    async def get_active_by_name(self, workspace_id: str, name: str) -> AgentDefinition | None:
        """返回 ``workspace_id`` 中名为 ``name`` 的活跃定义，或 ``None``。"""
        stmt = select(AgentDefinition).where(
            AgentDefinition.workspace_id == workspace_id,
            AgentDefinition.name == name,
            AgentDefinition.is_active.is_(True),
        )
        result: AgentDefinition | None = await self.session.scalar(stmt)
        return result

    async def list_active(self, workspace_id: str) -> Sequence[AgentDefinition]:
        """返回 ``workspace_id`` 的全部活跃定义，最新的在前。"""
        stmt = (
            select(AgentDefinition)
            .where(
                AgentDefinition.workspace_id == workspace_id,
                AgentDefinition.is_active.is_(True),
            )
            .order_by(AgentDefinition.created_at.desc(), AgentDefinition.id.desc())
        )
        return (await self.session.scalars(stmt)).all()

    async def deactivate(self, workspace_id: str, name: str) -> bool:
        """软删除：把 ``is_active`` 置为 False。

        当且仅当找到并更新了一行活跃记录时返回 ``True``。

        """
        row = await self.get_active_by_name(workspace_id, name)
        if row is None:
            return False
        row.is_active = False
        row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return True

    async def update_spec(
        self,
        workspace_id: str,
        name: str,
        spec_yaml: str,
        spec_version: str,
    ) -> AgentDefinition | None:
        """更新活跃定义的 YAML spec 与版本。

        返回更新后的行；不存在活跃行时返回 ``None``。

        """
        row = await self.get_active_by_name(workspace_id, name)
        if row is None:
            return None
        row.spec_yaml = spec_yaml
        row.spec_version = spec_version
        row.updated_at = datetime.now(UTC)
        await self.session.flush()
        return row
