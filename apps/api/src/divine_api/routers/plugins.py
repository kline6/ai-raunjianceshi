"""插件市场 + 发现端点（M9-4）。

路由
------
GET  /api/v1/plugins/marketplace            列出所有 PluginManifest 行（公开）
GET  /api/v1/plugins/marketplace/{name}     获取单个 manifest（公开）
POST /api/v1/plugins/marketplace            提交新 manifest（ADMIN/OWNER）
GET  /api/v1/plugins/reporters              列出已注册的报告器
GET  /api/v1/plugins/integration-adapters   列出自定义集成适配器类型
GET  /api/v1/plugins/mcp-providers          列出已发现的自定义 MCP 服务商

市场读取端点刻意不做认证，使 OSS 用户无需登录即可浏览
可用插件。POST（提交）端点要求 ADMIN 或 OWNER 角色，
因为我们目前还没有社区审核队列。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.repositories.plugin_manifests import (
    PluginManifestCreate,
    PluginManifestRepo,
)
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext
from divine_api.services.custom_integration_service import (
    CUSTOM_INTEGRATION_ADAPTERS,
)
from divine_api.services.reporter_registry import reporter_registry

router = APIRouter(prefix="/api/v1/plugins", tags=["plugins"])

_ADMIN_ROLES: set[Role] = {Role.ADMIN, Role.OWNER}
_admin_dep = require_role(_ADMIN_ROLES)


# ---------------------------------------------------------------------------
# 响应结构
# ---------------------------------------------------------------------------


class PluginManifestOut(BaseModel):
    id: str
    name: str
    display_name: str
    description: str
    version: str
    plugin_type: str
    author: str | None
    homepage_url: str | None
    install_command: str | None
    is_official: bool
    is_community: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class PluginManifestSubmit(BaseModel):
    name: str
    display_name: str
    description: str = ""
    version: str
    plugin_type: str
    author: str | None = None
    homepage_url: str | None = None
    install_command: str | None = None


class ReporterInfo(BaseModel):
    name: str


class IntegrationAdapterInfo(BaseModel):
    kind: str


class CustomMcpProviderInfo(BaseModel):
    name: str
    transport: str
    version: str | None = None


# ---------------------------------------------------------------------------
# 市场端点
# ---------------------------------------------------------------------------


@router.get(
    "/marketplace",
    response_model=list[PluginManifestOut],
    summary="List all plugin manifests (public)",
)
async def list_marketplace(
    plugin_type: str | None = Query(default=None, description="按 plugin_type 过滤"),
    session: AsyncSession = Depends(get_async_session),
) -> list[PluginManifestOut]:
    """返回所有已注册的插件 manifest，可按类型过滤。"""
    rows = await PluginManifestRepo(session).list_all(plugin_type=plugin_type)
    return [PluginManifestOut.model_validate(r) for r in rows]


@router.get(
    "/marketplace/{name}",
    response_model=PluginManifestOut,
    summary="Get one plugin manifest by name (public)",
)
async def get_marketplace_entry(
    name: str,
    session: AsyncSession = Depends(get_async_session),
) -> PluginManifestOut:
    """按唯一名称返回单个插件 manifest。"""
    row = await PluginManifestRepo(session).get_by_name(name)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"plugin {name!r} not found",
        )
    return PluginManifestOut.model_validate(row)


@router.post(
    "/marketplace",
    response_model=PluginManifestOut,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a new plugin manifest (ADMIN/OWNER)",
)
async def submit_marketplace_entry(
    body: PluginManifestSubmit,
    ctx: TenantContext = Depends(_admin_dep),
    session: AsyncSession = Depends(get_async_session),
) -> PluginManifestOut:
    """注册一个新的社区插件 manifest。

    只有 ADMIN 或 OWNER 可以提交。名称必须全局唯一。
    """
    existing = await PluginManifestRepo(session).get_by_name(body.name)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"plugin {body.name!r} already exists",
        )
    dto = PluginManifestCreate(
        name=body.name,
        display_name=body.display_name,
        description=body.description,
        version=body.version,
        plugin_type=body.plugin_type,
        author=body.author,
        homepage_url=body.homepage_url,
        install_command=body.install_command,
        is_official=False,
        is_community=True,
    )
    row = await PluginManifestRepo(session).create(dto)
    await session.commit()
    await session.refresh(row)
    return PluginManifestOut.model_validate(row)


# ---------------------------------------------------------------------------
# 进程内注册表自省端点
# ---------------------------------------------------------------------------


@router.get(
    "/reporters",
    response_model=list[ReporterInfo],
    summary="List registered reporter plugins",
)
async def list_reporters() -> list[ReporterInfo]:
    """返回所有已注册报告器插件实例的名称。"""
    return [ReporterInfo(name=n) for n in reporter_registry.list_all()]


@router.get(
    "/integration-adapters",
    response_model=list[IntegrationAdapterInfo],
    summary="List custom integration adapter kinds",
)
async def list_integration_adapters() -> list[IntegrationAdapterInfo]:
    """返回所有已注册自定义集成适配器的类型。"""
    return [IntegrationAdapterInfo(kind=k) for k in sorted(CUSTOM_INTEGRATION_ADAPTERS)]


@router.get(
    "/mcp-providers",
    response_model=list[CustomMcpProviderInfo],
    summary="List discovered custom MCP entry-point providers",
)
async def list_custom_mcp_providers() -> list[CustomMcpProviderInfo]:
    """返回经 divine.mcp_providers entry group 发现的自定义 MCP 服务商。"""
    from divine_mcp.entrypoints.loader import discover_custom_mcp_providers

    classes = discover_custom_mcp_providers()
    return [
        CustomMcpProviderInfo(
            name=cls.spec.name,
            transport=cls.spec.transport,
            version=cls.spec.version,
        )
        for cls in classes
    ]
