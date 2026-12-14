"""API key 认证——让 MCP / SDK / CI 客户端访问工作区。

两个依赖：

* :func:`require_api_key`——仅接受 key 的路由（例如 ``whoami`` 校验探针）。
* :func:`tenant_via_api_key_or_session`——同时接受会话 cookie/JWT 或 ``sk_divine_`` key，使同一编程接口既能服务已登录的人，也能服务持有 key 的机器。

安全：一把 key 只绑定一个工作区（其 ``workspace_id``）。请求以 key 认证时，忽略客户端自带的任何工作区，把租户固定到 key 所属工作区——并直接拒绝不匹配的 ``X-Workspace-Id``。因此 key 永远碰不到其他工作区的数据，被吊销/过期的 key 解析为空（401）。key 以最小权限的 ``QA`` 角色行事：可以跑测试、接收结果，不能管理成员或 key。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.tenancy import Membership
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.auth.manager import current_active_user_optional
from divine_api.deps.scope import TenantContext, _resolve_workspace_id
from divine_api.services.api_key_service import KEY_PREFIX, authenticate

if TYPE_CHECKING:
    from divine_db.models.user import User


@dataclass(frozen=True)
class ApiKeyPrincipal:
    """有效 API key 解析出的身份。"""

    workspace_id: str
    user_id: str | None
    key_id: str
    key_name: str


def _extract_token(request: Request, x_api_key: str | None) -> str | None:
    """从 ``X-API-Key`` 或 ``Authorization: Bearer`` 中取出 ``sk_divine_`` 令牌。"""
    if x_api_key and x_api_key.startswith(KEY_PREFIX):
        return x_api_key
    auth = request.headers.get("Authorization")
    if auth and auth.lower().startswith("bearer "):
        candidate = auth[7:].strip()
        if candidate.startswith(KEY_PREFIX):
            return candidate
    return None


async def resolve_api_key_principal(
    request: Request,
    session: AsyncSession,
    x_api_key: str | None,
) -> ApiKeyPrincipal | None:
    """返回有效 key 对应的主体，否则 ``None``（无令牌 / 无效）。"""
    token = _extract_token(request, x_api_key)
    if token is None:
        return None
    row = await authenticate(session, token)
    if row is None:
        return None
    return ApiKeyPrincipal(
        workspace_id=row.workspace_id,
        user_id=str(row.created_by) if row.created_by is not None else None,
        key_id=row.id,
        key_name=row.name,
    )


async def require_api_key(
    request: Request,
    session: AsyncSession = Depends(get_async_session),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> ApiKeyPrincipal:
    """仅限 key 的门禁：未携带有效 ``sk_divine_`` key 时返回 401。"""
    principal = await resolve_api_key_principal(request, session, x_api_key)
    if principal is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="valid API key required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


async def tenant_via_api_key_or_session(
    request: Request,
    session: AsyncSession = Depends(get_async_session),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    user: User | None = Depends(current_active_user_optional),
) -> TenantContext:
    """优先用 API key 解析租户，否则回落到会话用户。"""
    principal = await resolve_api_key_principal(request, session, x_api_key)
    if principal is not None:
        # key 固定在自己的工作区——拒绝冲突的请求头，
        # 客户端无法借 key 串到别的租户。
        if x_workspace_id is not None and x_workspace_id != principal.workspace_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="API key is not valid for the requested workspace",
            )
        return TenantContext(
            workspace_id=principal.workspace_id,
            user_id=str(principal.user_id or principal.key_id),
            role=Role.QA,
        )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required: sign in or supply an API key",
            headers={"WWW-Authenticate": "Bearer"},
        )

    path_ws = request.path_params.get("workspaceId")
    query_ws = request.query_params.get("workspaceId")
    workspace_id = _resolve_workspace_id(
        x_workspace_id, path_ws if isinstance(path_ws, str) else None, query_ws
    )
    membership = await session.scalar(
        select(Membership).where(
            Membership.workspace_id == workspace_id,
            Membership.user_id == user.id,
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="user is not a member of the requested workspace",
        )
    return TenantContext(workspace_id=workspace_id, user_id=str(user.id), role=membership.role)


def require_api_key_or_role(
    allowed: set[Role] | frozenset[Role], message: str | None = None
) -> Callable[[TenantContext], TenantContext]:
    """对通过 API key 或会话认证的调用方执行角色权限校验。"""
    frozen_allowed = frozenset(allowed)

    def _checker(
        ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    ) -> TenantContext:
        if ctx.role not in frozen_allowed:
            detail = message or f"role '{ctx.role.value}' is not permitted on this endpoint"
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=detail,
            )
        return ctx

    return _checker
