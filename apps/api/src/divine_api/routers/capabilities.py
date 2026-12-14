"""公开的工作区能力发现端点。

工作区请求头决定当前生效的 LLM 配置。工作区 id 未知或缺失时
返回登录页使用的未认证基线。
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.repositories.llm_configs import LLMConfigRepo
from divine_db.repositories.mcp_providers import McpProviderRepo
from divine_db.repositories.workspace_capabilities import WorkspaceCapabilityRepo
from divine_db.repositories.workspaces import WorkspaceRepo
from divine_shared.schemas.capabilities import Capabilities

from divine_api.auth.db import get_async_session
from divine_api.capabilities import build_base_capabilities, build_workspace_overlay

router = APIRouter(tags=["meta"])


def _base_capabilities(request: Request) -> Capabilities:
    """返回启动时解析出的基线能力；未设置时重新计算。

    ``app.state.capabilities`` 由 lifespan 钩子填充；该兜底逻辑
    使端点即使在托管 lifespan 之外被查询也仍可用。
    """
    cached = getattr(request.app.state, "capabilities", None)
    if isinstance(cached, Capabilities):
        return cached
    return build_base_capabilities()


@router.get("/capabilities", response_model=Capabilities, response_model_by_alias=True)
async def get_capabilities(
    request: Request,
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    session: AsyncSession = Depends(get_async_session),
) -> Capabilities:
    """返回解析后的能力；工作区配置存在时叠加它。"""
    base = _base_capabilities(request)
    if not x_workspace_id:
        return base

    workspace = await WorkspaceRepo(session).get_by_id(x_workspace_id)
    if workspace is None:
        return base

    workspace_capability = await WorkspaceCapabilityRepo(session).get(x_workspace_id)
    active_llm_config = await LLMConfigRepo(session).get_active(x_workspace_id)
    mcp_providers = await McpProviderRepo(session).list_by_workspace(x_workspace_id)
    return build_workspace_overlay(
        base,
        workspace_capability=workspace_capability,
        active_llm_config=active_llm_config,
        mcp_providers=mcp_providers,
    )


@router.get("/capabilities/health", response_model_by_alias=True)
async def get_capabilities_health(request: Request) -> dict[str, object]:
    """轻量级进程存活探针。"""
    started_at = getattr(request.app.state, "started_at", None)
    uptime = int(time.monotonic() - started_at) if isinstance(started_at, float) else 0
    return {"status": "ok", "uptimeSec": uptime}
