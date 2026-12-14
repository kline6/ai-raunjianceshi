"""代理插件 CRUD 端点——/api/v1/agent-plugins（M8-1..3）。

暴露工作区注册的代理定义，以及通过 ``divine.plugins`` entry-point 组
发现的系统插件。

端点：
  GET  /agent-plugins          —— 列出工作区定义 + 已发现的系统插件
  POST /agent-plugins          —— 注册新定义（YAML 请求体），ADMIN/OWNER
  GET  /agent-plugins/{name}   —— 获取单个（工作区或系统）
  PATCH /agent-plugins/{name}  —— 更新规格，ADMIN/OWNER
  DELETE /agent-plugins/{name} —— 软停用，ADMIN/OWNER

系统插件（来自 PLUGIN_REGISTRY）以只读方式返回；列表端点上，同名的
工作区定义会遮蔽系统插件。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from divine_agent.plugin_sdk.base import AgentPluginSpec
from divine_agent.plugin_sdk.registry import PLUGIN_REGISTRY
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.services.agent_definition_service import (
    AgentDefinitionService,
    AgentSpecValidationError,
    DuplicateAgentDefinitionError,
)

router = APIRouter(prefix="/api/v1", tags=["agent-plugins"])

_ADMIN_ROLES = {Role.ADMIN, Role.OWNER}

# ---------------------------------------------------------------------------
# 数据结构定义
# ---------------------------------------------------------------------------


class AgentDefinitionBody(BaseModel):
    """POST / PATCH 的请求体——原始 YAML 规格。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    spec_yaml: str = Field(
        description="序列化为 YAML 的完整 AgentPluginSpec。",
        min_length=10,
    )


class AgentDefinitionRead(BaseModel):
    """单个代理定义的响应结构。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    name: str
    spec_version: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
    # 解析后的规格字段（便于展示的反规范化字段）
    spec: AgentPluginSpec | None = None


class SystemPluginRead(BaseModel):
    """系统（经 entry point 发现的）插件的响应结构。"""

    source: str = "system"
    spec: AgentPluginSpec


class AgentPluginListResponse(BaseModel):
    """工作区定义与系统插件的合并列表。"""

    workspace_definitions: list[AgentDefinitionRead]
    system_plugins: list[SystemPluginRead]


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------


def _parse_spec_safe(spec_yaml: str) -> AgentPluginSpec | None:
    """返回解析后的规格或 None（仅用于展示；校验错误已在上游捕获）。"""
    try:
        import yaml

        data = yaml.safe_load(spec_yaml)
        if isinstance(data, dict):
            return AgentPluginSpec.model_validate(data)
    except Exception:
        pass
    return None


def _to_read(row: object) -> AgentDefinitionRead:
    """把 ORM 的 AgentDefinition 行转换成响应结构。"""
    from divine_db.models.agent_definition import AgentDefinition

    assert isinstance(row, AgentDefinition)
    return AgentDefinitionRead(
        id=row.id,
        workspace_id=row.workspace_id,
        name=row.name,
        spec_version=row.spec_version,
        is_active=row.is_active,
        created_at=row.created_at,
        updated_at=row.updated_at,
        spec=_parse_spec_safe(row.spec_yaml),
    )


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/agent-plugins", response_model=AgentPluginListResponse)
async def list_agent_plugins(
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> AgentPluginListResponse:
    """列出工作区的代理定义与系统发现的插件。"""
    svc = AgentDefinitionService(session)
    ws_rows = await svc.list_definitions(ctx.workspace_id)
    system = [SystemPluginRead(spec=s) for s in PLUGIN_REGISTRY.list_all()]
    return AgentPluginListResponse(
        workspace_definitions=[_to_read(r) for r in ws_rows],
        system_plugins=system,
    )


@router.post(
    "/agent-plugins",
    response_model=AgentDefinitionRead,
    status_code=status.HTTP_201_CREATED,
)
async def register_agent_plugin(
    body: AgentDefinitionBody,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> AgentDefinitionRead:
    """从 YAML 规格注册新的工作区代理定义。"""
    svc = AgentDefinitionService(session)
    try:
        row = await svc.register_definition(
            workspace_id=ctx.workspace_id,
            spec_yaml=body.spec_yaml,
            user_id=ctx.user_id,
        )
    except AgentSpecValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": {"code": "AGENT_SPEC_INVALID", "message": exc.detail}},
        ) from exc
    except DuplicateAgentDefinitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "AGENT_DEFINITION_DUPLICATE",
                    "message": str(exc),
                }
            },
        ) from exc
    await session.commit()
    return _to_read(row)


@router.get("/agent-plugins/{name}", response_model=AgentDefinitionRead)
async def get_agent_plugin(
    name: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> AgentDefinitionRead:
    """按名称返回单个工作区代理定义。"""
    svc = AgentDefinitionService(session)
    row = await svc.get_definition(ctx.workspace_id, name)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": {"code": "AGENT_DEFINITION_NOT_FOUND", "message": f"{name!r} not found"}
            },
        )
    return _to_read(row)


@router.patch("/agent-plugins/{name}", response_model=AgentDefinitionRead)
async def update_agent_plugin(
    name: str,
    body: AgentDefinitionBody,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> AgentDefinitionRead:
    """更新已有工作区代理定义的 YAML 规格。"""
    svc = AgentDefinitionService(session)
    try:
        row = await svc.update_definition(
            workspace_id=ctx.workspace_id,
            name=name,
            spec_yaml=body.spec_yaml,
            user_id=ctx.user_id,
        )
    except AgentSpecValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": {"code": "AGENT_SPEC_INVALID", "message": exc.detail}},
        ) from exc
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": {"code": "AGENT_DEFINITION_NOT_FOUND", "message": f"{name!r} not found"}
            },
        ) from exc
    await session.commit()
    return _to_read(row)


@router.delete(
    "/agent-plugins/{name}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_agent_plugin(
    name: str,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """软停用某个工作区代理定义。"""
    svc = AgentDefinitionService(session)
    deleted = await svc.deactivate_definition(
        workspace_id=ctx.workspace_id,
        name=name,
        user_id=ctx.user_id,
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": {"code": "AGENT_DEFINITION_NOT_FOUND", "message": f"{name!r} not found"}
            },
        )
    await session.commit()
