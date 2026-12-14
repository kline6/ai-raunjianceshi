"""程序化 API 密钥——设置 → API 密钥 / MCP 配置（docs/API.md §3.x）。

接口面：

* ``GET    /api/v1/workspaces/:id/api-keys``        —— 列出有效密钥（成员）
* ``POST   /api/v1/workspaces/:id/api-keys``        —— 生成密钥，明文只返回一次（ADMIN+）
* ``DELETE /api/v1/workspaces/:id/api-keys/:keyId`` —— 吊销（ADMIN+）

密钥用于让 MCP / SDK / CI 客户端认证到本工作区。只存储 SHA-256
哈希；明文仅在创建时返回一次。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.api_key import ApiKey
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.deps.api_key import ApiKeyPrincipal, require_api_key
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext
from divine_api.deps.tier import workspace_llm_status
from divine_api.schemas.api_keys import (
    ApiKeyCreated,
    ApiKeyCreateRequest,
    ApiKeyItem,
    ApiKeyList,
    ApiKeyWhoami,
)
from divine_api.services import api_key_service

router = APIRouter(prefix="/api/v1", tags=["api-keys"])

#: 生成/吊销密钥属 QA+；VIEWER 被排除，因为密钥以 ``Role.QA``
#: 身份认证（见 ``deps/api_key.py``）——允许只读成员生成密钥
#: 会造成权限提升。
_WRITER_ROLES = {Role.QA, Role.ADMIN, Role.OWNER}
_ADMIN_ROLES = {Role.ADMIN, Role.OWNER}


@router.get("/api-keys/whoami", response_model=ApiKeyWhoami)
async def whoami(
    principal: ApiKeyPrincipal = Depends(require_api_key),
    session: AsyncSession = Depends(get_async_session),
) -> ApiKeyWhoami:
    """校验密钥：返回它认证到的工作区。无效时 401。

    CLI / MCP 配置在正式使用前用它确认 ``DIVINE_API_KEY`` 可用。
    """
    return ApiKeyWhoami(
        workspace_id=principal.workspace_id,
        key_id=principal.key_id,
        key_name=principal.key_name,
        llm_status=await workspace_llm_status(session, principal.workspace_id),
    )


def _to_item(row: ApiKey, *, include_key: bool) -> ApiKeyItem:
    return ApiKeyItem(
        id=row.id,
        name=row.name,
        key_prefix=row.key_prefix,
        # 解密出的完整令牌，使它的所有者（或管理员）能重新复制。只有
        # 管理员接口面与创建时的响应会携带它。
        key=row.key_encrypted if include_key else None,
        created_at=row.created_at,
        last_used_at=row.last_used_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
    )


@router.get("/workspaces/{workspaceId}/api-keys", response_model=ApiKeyList)
async def list_keys(
    # QA+ 可以列出密钥。对在加密列引入之前创建的密钥，列表会携带
    # 解密后的令牌，因此非管理员只能看到自己的密钥——
    # ``key`` 仅在管理员接口面上保留值。
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> ApiKeyList:
    admin = ctx.role in _ADMIN_ROLES
    rows = await api_key_service.list_api_keys(
        session, ctx.workspace_id, created_by=None if admin else ctx.user_id
    )
    return ApiKeyList(items=[_to_item(r, include_key=admin) for r in rows])


@router.post(
    "/workspaces/{workspaceId}/api-keys",
    response_model=ApiKeyCreated,
    status_code=status.HTTP_201_CREATED,
)
async def create_key(
    body: ApiKeyCreateRequest,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> ApiKeyCreated:
    row, token = await api_key_service.create_api_key(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        name=body.name,
        expires_in_days=body.expires_in_days,
    )
    await session.commit()
    item = _to_item(row, include_key=True)
    # ``item.key`` 已携带令牌（从该行解密而来）；确保即使未配置
    # 加密，也仍返回刚生成的明文。
    return ApiKeyCreated(**{**item.model_dump(), "key": token})


@router.delete(
    "/workspaces/{workspaceId}/api-keys/{keyId}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def revoke_key(
    keyId: str,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    row = await api_key_service.revoke_api_key(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        key_id=keyId,
        owner_id=None if ctx.role in _ADMIN_ROLES else ctx.user_id,
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="api key not found")
    await session.commit()
