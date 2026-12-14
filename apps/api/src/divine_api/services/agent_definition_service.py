"""AgentDefinitionService——加载、校验并存储工作区的代理定义（M8）。

业务规则：
- 持久化之前，YAML 会按 AgentPluginSpec 校验。
- 同一工作区内重名的活跃定义 → DuplicateAgentDefinitionError（→ 409）。
- 停用是软删除（is_active=False）；历史保留以供审计。
- 所有变更都会写一行显式的 write_audit。
- 注册与列举定义不需要 LLM；调用才需要。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import yaml
from pydantic import ValidationError
from divine_agent.plugin_sdk.base import AgentPluginSpec
from divine_db.audit import write_audit
from divine_db.repositories.agent_definitions import (
    AgentDefinitionCreate,
    AgentDefinitionRepo,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_db.models.agent_definition import AgentDefinition


class DuplicateAgentDefinitionError(Exception):
    """当同名的活跃定义已存在时抛出。"""

    def __init__(self, name: str) -> None:
        super().__init__(f"active agent definition {name!r} already exists in this workspace")
        self.name = name


class AgentSpecValidationError(Exception):
    """当提交的 YAML 无法解析为合法的 AgentPluginSpec 时抛出。"""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class AgentDefinitionService:
    """工作区代理插件定义的 CRUD 服务。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = AgentDefinitionRepo(session)

    async def list_definitions(self, workspace_id: str) -> list[AgentDefinition]:
        """返回该工作区的全部活跃定义，最新的在前。"""
        rows = await self._repo.list_active(workspace_id)
        return list(rows)

    async def get_definition(self, workspace_id: str, name: str) -> AgentDefinition | None:
        """返回 ``name`` 对应的活跃定义，不存在则为 ``None``。"""
        return await self._repo.get_active_by_name(workspace_id, name)

    async def register_definition(
        self,
        *,
        workspace_id: str,
        spec_yaml: str,
        user_id: str | None,
    ) -> AgentDefinition:
        """校验 YAML 规格并插入一行新的代理定义。

                抛出：
                    AgentSpecValidationError：YAML 非法或未通过 AgentPluginSpec 校验。
                    DuplicateAgentDefinitionError：已存在同名的活跃定义。
        """
        spec = _parse_spec(spec_yaml)
        existing = await self._repo.get_active_by_name(workspace_id, spec.name)
        if existing is not None:
            raise DuplicateAgentDefinitionError(spec.name)

        dto = AgentDefinitionCreate(
            workspace_id=workspace_id,
            name=spec.name,
            spec_yaml=spec_yaml,
            spec_version=spec.version,
            created_by=str(user_id) if user_id is not None else None,
        )
        row = await self._repo.create(dto)
        await write_audit(
            self._session,
            workspace_id=workspace_id,
            user_id=str(user_id) if user_id is not None else None,
            action="insert",
            resource_type="agent_definition",
            resource_id=row.id,
            metadata={"name": spec.name, "version": spec.version},
        )
        return row

    async def update_definition(
        self,
        *,
        workspace_id: str,
        name: str,
        spec_yaml: str,
        user_id: str | None,
    ) -> AgentDefinition:
        """替换某个已有活跃定义的 YAML 规格。

                抛出：
                    AgentSpecValidationError：新 YAML 未通过校验。
                    KeyError：找不到 ``name`` 对应的活跃定义。
        """
        spec = _parse_spec(spec_yaml)
        row = await self._repo.update_spec(workspace_id, name, spec_yaml, spec.version)
        if row is None:
            raise KeyError(f"agent definition {name!r} not found in workspace")
        await write_audit(
            self._session,
            workspace_id=workspace_id,
            user_id=str(user_id) if user_id is not None else None,
            action="update",
            resource_type="agent_definition",
            resource_id=row.id,
            metadata={"name": name, "new_version": spec.version},
        )
        return row

    async def deactivate_definition(
        self,
        *,
        workspace_id: str,
        name: str,
        user_id: str | None,
    ) -> bool:
        """软删除一个活跃定义。

                当且仅当确有行被停用时返回 ``True``，未找到则返回 ``False``。
        """
        row = await self._repo.get_active_by_name(workspace_id, name)
        if row is None:
            return False
        deactivated = await self._repo.deactivate(workspace_id, name)
        if deactivated:
            await write_audit(
                self._session,
                workspace_id=workspace_id,
                user_id=str(user_id) if user_id is not None else None,
                action="delete",
                resource_type="agent_definition",
                resource_id=row.id,
                metadata={"name": name},
            )
        return deactivated


def _parse_spec(spec_yaml: str) -> AgentPluginSpec:
    """把原始 YAML 解析并校验为 AgentPluginSpec。

        任何解析或校验失败都抛 AgentSpecValidationError。
    """
    try:
        data = yaml.safe_load(spec_yaml)
    except yaml.YAMLError as exc:
        raise AgentSpecValidationError(f"invalid YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise AgentSpecValidationError("YAML must be a mapping (dict), not a list or scalar")

    try:
        return AgentPluginSpec.model_validate(data)
    except ValidationError as exc:
        raise AgentSpecValidationError(str(exc)) from exc
