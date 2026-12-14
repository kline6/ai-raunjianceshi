"""多租户作用域——按请求解析当前 :class:`TenantContext`。

所有工作区级服务都接收 ``TenantContext``，从而把查询约束在 ``ctx.workspace_id`` 上。上下文由已认证用户加请求的工作区解析而来，工作区可通过 ``X-Workspace-Id`` 请求头或 ``workspaceId`` 路径参数传入。

优先级与校验（M1a）：
  * 请求头优先；若头与路径同时存在且不一致 → 400。
  * 两者都不存在 → 400（M1a 要求显式工作区，不会悄悄回落到某个「默认」工作区）。
  * 工作区存在但用户不是其成员 → 403。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.tenancy import Membership
from divine_db.models.user import User
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.auth.manager import current_active_user


@dataclass(frozen=True)
class TenantContext:
    """当前请求解析出的租户边界。"""

    workspace_id: str
    user_id: str
    role: Role


def _resolve_workspace_id(
    header_ws: str | None, path_ws: str | None, query_ws: str | None = None
) -> str:
    """套用「请求头优先」及 M1a 的 400 规则，返回工作区 id。

    ``query_ws`` 是优先级最低的回落项：它的存在是为了让浏览器资源加载（原始产物路由上的 ``<img>``/``<video>`` src）能用 ``?workspaceId=`` 带上工作区——它们发不出 ``X-Workspace-Id`` 自定义头。成员校验仍在下游执行，因此这不构成对租户边界的削弱。
    """
    if header_ws is not None and path_ws is not None and header_ws != path_ws:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Workspace-Id header does not match workspaceId path parameter",
        )
    resolved = header_ws or path_ws or query_ws
    if resolved is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="workspace not specified: pass X-Workspace-Id header or workspaceId path",
        )
    return resolved


async def get_tenant_context(
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
) -> TenantContext:
    """FastAPI 依赖：为请求构建 :class:`TenantContext`。

    路径中的工作区取自 ``request.path_params``（键 ``workspaceId``），而不是声明 ``Path(...)``——FastAPI 的路径参数无法可选，而这个依赖也用在仅有请求头（无工作区路径）的路由上。工作区缺失或冲突时抛 400，用户非成员时抛 403。
    """
    path_ws = request.path_params.get("workspaceId")
    workspace_id_path = path_ws if isinstance(path_ws, str) else None
    query_ws = request.query_params.get("workspaceId")
    workspace_id = _resolve_workspace_id(x_workspace_id, workspace_id_path, query_ws)
    user_id: uuid.UUID = user.id
    membership = await session.scalar(
        select(Membership).where(
            Membership.workspace_id == workspace_id,
            Membership.user_id == user_id,
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "WORKSPACE_MEMBERSHIP_REVOKED",
                "message": "user is not a member of the requested workspace",
            },
        )
    return TenantContext(
        workspace_id=workspace_id,
        user_id=str(user_id),
        role=membership.role,
    )


def require_workspace_membership(
    ctx: TenantContext = Depends(get_tenant_context),
) -> TenantContext:
    """所有工作区级只读路由的认证 + 成员门禁（Task 7）。

    对 :func:`get_tenant_context` 的薄别名：未认证时内层依赖经 ``current_active_user`` 产出 401，用户不是 ``X-Workspace-Id`` 工作区成员时成员查询产出 403，缺请求头时产出 400。返回解析出的 :class:`TenantContext`。
    """
    return ctx
