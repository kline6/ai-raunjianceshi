"""工作区成员仓储（M1d-28）。

``/settings/workspace`` 的 Members 标签页通过以下接口变更该表：

* ``POST   /workspaces/:id/members``           —— 按邮箱 + 角色邀请
* ``PATCH  /workspaces/:id/members/:user_id``  —— 变更角色
* ``DELETE /workspaces/:id/members/:user_id``  —— 移除成员

三者共用下方同样的工作区作用域查询。服务层在
降级/移除之前会查询唯一 OWNER 守卫（``count_owners``），
以 ``SOLE_OWNER_PROTECTED``（400）呈现，同时绝不让
工作区失去属主。

"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from divine_db.models.tenancy import Membership
from divine_db.models.user import User
from divine_shared.domain.enums import Role

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class WorkspaceMembershipRepo:
    """M1d-28 设置所用的工作区作用域成员读 + 写。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, workspace_id: str, user_id: uuid.UUID) -> Membership | None:
        result: Membership | None = await self.session.scalar(
            select(Membership)
            .where(Membership.workspace_id == workspace_id, Membership.user_id == user_id)
            .options(selectinload(Membership.user))
        )
        return result

    async def find_user_by_email(self, email: str) -> User | None:
        """不区分大小写的邮箱查找 —— 按邮箱邀请能命中已有用户。"""
        result: User | None = await self.session.scalar(
            select(User).where(func.lower(User.email) == email.lower())
        )
        return result

    async def add(self, *, workspace_id: str, user_id: uuid.UUID, role: Role) -> Membership:
        """插入一行新成员关系并 flush，使主键 + ``created_at`` 解析出来。"""
        row = Membership(workspace_id=workspace_id, user_id=user_id, role=role)
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row, ["user"])
        return row

    async def change_role(self, membership: Membership, role: Role) -> Membership:
        membership.role = role
        await self.session.flush()
        return membership

    async def delete(self, membership: Membership) -> None:
        await self.session.delete(membership)
        await self.session.flush()

    async def count_owners(self, workspace_id: str) -> int:
        """返回某工作区 ``OWNER`` 角色成员的数量。

        支撑唯一 OWNER 守卫 —— 降级/移除最后一个 OWNER 必须以
        ``SOLE_OWNER_PROTECTED`` 失败，于是工作区保持可管理。

        """
        result = await self.session.scalar(
            select(func.count())
            .select_from(Membership)
            .where(Membership.workspace_id == workspace_id, Membership.role == Role.OWNER)
        )
        return int(result or 0)


async def create_placeholder_user(
    session: AsyncSession, *, email: str, name: str | None = None
) -> User:
    """为按邮箱邀请中不匹配任何既有用户的情形插入一行 User。

    完整的邀请邮件流程（校验令牌、设置密码页）
    超出 M1d-28 范围 —— 我们创建一个未校验、未激活的用户，
    配一段随机不可用的密码哈希，好让成员关系能挂上。后续的
    邀请系统（M2+）会在首次登录时激活账号。

    ``hashed_password`` 用每行随机的 base64 令牌填充，于是该行
    不会在（理论上的）密码约束上冲突，而用户在邀请流程
    完成之前确实无法用密码登录。

    """
    import base64
    import secrets

    row = User(
        id=uuid.uuid4(),
        email=email,
        # 32 字节随机值，经 base64 编码 → 按设计不是合法的密码哈希。
        hashed_password="!" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        is_active=False,
        is_superuser=False,
        is_verified=False,
        name=name or email.split("@", 1)[0],
    )
    session.add(row)
    await session.flush()
    return row
