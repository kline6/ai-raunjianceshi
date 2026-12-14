"""口令管理服务。"""

from __future__ import annotations

import secrets
import uuid

from fastapi_users.password import PasswordHelper
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.user import User


class PasswordError(Exception):
    """口令服务的基础错误。"""


class InvalidCurrentPasswordError(PasswordError):
    """当前口令未通过校验。"""


class UserNotFoundError(PasswordError):
    """目标用户不存在。"""


class PasswordService:
    """修改自己的口令与超管重置口令的操作。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.password_helper = PasswordHelper()

    async def change_own_password(
        self, *, user: User, current_password: str, new_password: str
    ) -> None:
        # 先载入权威行，并针对**它的**哈希校验。
        # 注入的 ``user`` 可能携带陈旧的 ``hashed_password``（例如它在
        # 本请求更早时被轮换过），而我们即将改动该数据库行，
        # 因此校验与写入必须针对同一份权威状态。
        db_user = await self.session.get(User, user.id)
        if db_user is None:
            raise UserNotFoundError
        ok, _ = self.password_helper.verify_and_update(current_password, db_user.hashed_password)
        if not ok:
            raise InvalidCurrentPasswordError
        db_user.hashed_password = self.password_helper.hash(new_password)
        db_user.must_change_password = False
        await self.session.flush()

    async def reset_user_password_as_superadmin(
        self, *, actor: User, target_user_id: uuid.UUID
    ) -> str:
        # 重新载入执行者：权限检查必须读取权威数据库
        # 行，绝不要用传入对象上可能陈旧的 ``is_superuser``。
        db_actor = await self.session.get(User, actor.id)
        if db_actor is None or not db_actor.is_superuser:
            raise PermissionError
        target = await self.session.get(User, target_user_id)
        if target is None:
            raise UserNotFoundError
        temporary_password = secrets.token_urlsafe(18)
        target.hashed_password = self.password_helper.hash(temporary_password)
        target.must_change_password = True
        await self.session.flush()
        return temporary_password
