"""工作区自主度——设置 → 自动化（M3-15 / M3-16）。

接口面（docs/AUTONOMY.md §6）：

* ``GET /workspaces/:id/autonomy``——级别 + 覆盖项 + 计算出的 ``effective``
* ``PUT /workspaces/:id/autonomy``——设置级别 + 覆盖项（ADMIN+），写审计

级别与覆盖项持久化在 ``workspace_capabilities`` 上（级别列 +
``features_json['autonomy_overrides']``）。``effective`` 由服务端根据
级别与覆盖项算出，供 UI 直接使用。LLM 未就绪的工作区
只接受 ``manual``（``400 AUTONOMY_REQUIRES_LLM``）；未知的覆盖项键返回
``400 UNKNOWN_OVERRIDE_KEY``。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from divine_core.autonomy import KNOWN_OVERRIDE_KEYS
from divine_core.capabilities import LlmStatus
from divine_shared.domain.enums import AutonomyLevel, Role

from divine_api.auth.db import get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.services.autonomy_service import AutonomyError, AutonomyService, AutonomyView

router = APIRouter(prefix="/api/v1", tags=["autonomy"])

_ADMIN_ROLES = {Role.ADMIN, Role.OWNER}


class AutonomyResponse(BaseModel):
    """``GET`` / ``PUT`` 的响应——解析后的自主度状态。"""

    model_config = ConfigDict(populate_by_name=True)

    level: AutonomyLevel
    overrides: dict[str, bool]
    effective: dict[str, bool]
    llm_status: LlmStatus = Field(alias="llmStatus")
    known_override_keys: list[str] = Field(alias="knownOverrideKeys")
    updated_at: datetime | None = Field(default=None, alias="updatedAt")
    updated_by: str | None = Field(default=None, alias="updatedBy")


class AutonomyUpdate(BaseModel):
    """``PUT`` 请求体——新的级别 + 覆盖项（+ 可选的审计原因）。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    level: AutonomyLevel
    overrides: dict[str, bool] = Field(default_factory=dict)
    reason: str | None = None


def _to_response(view: AutonomyView) -> AutonomyResponse:
    return AutonomyResponse(
        level=view.level,
        overrides=view.overrides,
        effective=view.effective,
        llm_status=view.llm_status,
        known_override_keys=sorted(KNOWN_OVERRIDE_KEYS),
        updated_at=view.updated_at,
        updated_by=view.updated_by,
    )


@router.get("/workspaces/{workspaceId}/autonomy", response_model=AutonomyResponse)
async def get_autonomy(
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> AutonomyResponse:
    """返回工作区的自主度级别 + 覆盖项 + 生效映射。"""
    view = await AutonomyService(session, ctx).get()
    return _to_response(view)


@router.put("/workspaces/{workspaceId}/autonomy", response_model=AutonomyResponse)
async def put_autonomy(
    payload: AutonomyUpdate,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> AutonomyResponse:
    """设置工作区的自主度级别 + 覆盖项（ADMIN+，写审计）。"""
    try:
        view = await AutonomyService(session, ctx).set(
            level=payload.level, overrides=payload.overrides, reason=payload.reason
        )
    except AutonomyError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return _to_response(view)
