"""``GET /auth/me``——当前用户 + 成员关系（docs/API.md §3.1）。

用户作用域（**不是**工作区作用域）：它回答「我是谁、我能看到哪些
工作区」，因此只依赖 ``current_active_user`` + 一个 DB 会话，绝不依赖
``require_workspace_membership``。
"""

from __future__ import annotations

from divine_db.audit import write_audit
from divine_db.models.user import User
from divine_db.repositories.workspaces import WorkspaceRepo
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from divine_api.auth.db import get_async_session
from divine_api.auth.manager import current_active_user
from divine_api.auth.schemas import NameUpdateRequest
from divine_api.schemas.workspace import (
    MembershipPublic,
    MeResponse,
    WorkspacePublic,
)

router = APIRouter(prefix="/api/v1", tags=["auth"])


@router.get("/auth/me", response_model=MeResponse)
async def get_me(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> MeResponse:
    """返回已认证用户及其持有的全部工作区成员关系。"""
    memberships = await WorkspaceRepo(session).list_memberships_for_user(user.id)
    return MeResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        avatar_url=user.avatar_url,
        must_change_password=user.must_change_password,
        is_superuser=user.is_superuser,
        memberships=[
            MembershipPublic(
                workspace_id=m.workspace_id,
                role=m.role,
                workspace=WorkspacePublic.model_validate(m.workspace),
            )
            for m in memberships
        ],
    )


@router.patch("/auth/me", response_model=MeResponse)
async def update_own_name(
    body: NameUpdateRequest,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> MeResponse:
    """更新当前用户的显示名称。

    该路由挂在 ``/api/v1/auth/me`` 下（而不是 fastapi-users 未走代理的
    ``/users/me``），这样无需额外配置即可通过 Nginx 与 Vite
    代理访问。
    """
    old_name = user.name
    if old_name == body.name:
        # 无操作——只返回当前状态，不写入。
        return await get_me(user=user, session=session)

    user.name = body.name
    session.add(user)
    # 显示名称属于账户；不要把事件归入请求头指定或任意一个所属工作区。
    await write_audit(
        session,
        workspace_id=None,
        user_id=str(user.id),
        action="user.rename",
        resource_type="user",
        resource_id=str(user.id),
        metadata={"old_name": old_name, "new_name": body.name},
    )
    await session.commit()
    return await get_me(user=user, session=session)
