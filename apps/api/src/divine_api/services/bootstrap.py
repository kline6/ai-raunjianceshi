"""面向自托管运营者的首次安装引导。"""

from __future__ import annotations

import re
import uuid

from fastapi_users.password import PasswordHelper
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.tenancy import Membership
from divine_db.models.user import User
from divine_db.models.workspace import Workspace
from divine_db.models.workspace_capability import WorkspaceCapability
from divine_shared.domain.enums import AutonomyLevel, Role

from divine_api.settings import Settings


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "default-workspace"


async def bootstrap_first_install_superadmin(session: AsyncSession, settings: Settings) -> bool:
    """数据库中没有用户时，创建首个超管 + 默认工作区。

        仅当确有行被创建时返回 True。环境变量缺失或用户已存在
        时为空操作。
    """
    existing_users = await session.scalar(select(func.count()).select_from(User))
    if int(existing_users or 0) > 0:
        return False
    email = settings.superadmin_email.strip().lower()
    password = settings.superadmin_password
    if not email or not password:
        return False

    workspace_name = settings.superadmin_workspace_name.strip() or "Default Workspace"
    user = User(
        id=uuid.uuid4(),
        email=email,
        hashed_password=PasswordHelper().hash(password),
        is_active=True,
        is_superuser=True,
        is_verified=True,
        name=email.split("@", 1)[0],
    )
    workspace = Workspace(slug=_slugify(workspace_name), name=workspace_name)
    session.add_all([user, workspace])
    await session.flush()
    session.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.OWNER))
    session.add(
        WorkspaceCapability(
            workspace_id=workspace.id,
            autonomy_level=AutonomyLevel.MANUAL,
            features_json={},
        )
    )
    await session.flush()
    return True
