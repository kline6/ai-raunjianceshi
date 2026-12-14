"""基于数据库的 API 测试框架。

定义在一个唯一命名的模块中（不是 `conftest`）以便测试模块可以导入 `ApiDb` 用于类型提示，同时避免与 `packages/db/tests/conftest` 在 `mypy` 路径上发生冲突（两个都名为 `conftest` 的模块会导致歧义）。`conftest.py` 从这里导入 fixtures；测试从这里导入 :class:`ApiDb`。

下面的 `import fastapi_users.db` 热身操作是必要的：`fastapi_users.db` 在 `try/except ImportError` 块中填充其 SQLAlchemy 基类，当 `divine_db.models.user` 是第一个触发该导入（通过 `divine_db.models` 注册表在收集期间）时，会引发部分初始化级联。提前导入它（按第三方模块顺序排列在每个 `divine_*` 导入之前）可以先预热它。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

import fastapi_users.db as _fastapi_users_db  # noqa: F401 -- 热身，参见模块文档字符串
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from divine_api.auth.db import get_async_session
from divine_api.auth.manager import current_active_user, current_active_user_optional
from divine_api.main import create_app
from divine_db.base import Base
from divine_db.models.llm_config import LLMConfig
from divine_db.models.tenancy import Membership
from divine_db.models.user import User
from divine_db.models.workspace import Workspace
from divine_shared.domain.enums import Role


@dataclass
class ApiDb:
    """DB 端点测试的测试夹具。

    持有测试容器之上的会话工厂，并暴露 ``app_for`` / ``client``
    （构建一个覆盖了会话依赖与当前用户依赖的应用 / 客户端），
    以及轻量的 ``seed_*`` 辅助方法。测试通过 ``api_db`` 夹具使用它。
    """

    maker: async_sessionmaker[AsyncSession]

    def app_for(self, user: User | None) -> FastAPI:
        """构建一个覆盖会话依赖、并可选覆盖当前用户依赖的应用。

        传入 ``user=None`` 会保留 ``current_active_user`` 未被覆盖，于是真实的
        FastAPI-Users 依赖照常运行，未认证请求返回 401。
        """
        app = create_app()

        async def _override_session() -> AsyncIterator[AsyncSession]:
            async with self.maker() as session:
                yield session

        app.dependency_overrides[get_async_session] = _override_session
        if user is not None:
            app.dependency_overrides[current_active_user] = lambda: user
            app.dependency_overrides[current_active_user_optional] = lambda: user
        return app

    @asynccontextmanager
    async def client(
        self, user: User | None, *, llm_ready: bool = True, local_queue: bool = False
    ) -> AsyncIterator[AsyncClient]:
        """生成一个生命周期绑定的客户端，默认按工作区已就绪处理。

        多数端点测试会测到门禁之后的行为；需要未配置 / 未验证的路径时，
        用 ``llm_ready=False`` 显式退出。
        """
        if user is not None and llm_ready:
            await self._ensure_ready_llms(user.id)
        app = self.app_for(user)
        if local_queue:
            from divine_api.deps.arq import get_arq

            app.dependency_overrides[get_arq] = lambda: None
        async with LifespanManager(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as c:
                yield c

    async def _ensure_ready_llms(self, user_id: uuid.UUID) -> None:
        """为 ``user_id`` 的每个工作区提供一个验证过的确定性提供者。"""
        async with self.maker() as session:
            workspace_ids = list(
                await session.scalars(
                    select(Membership.workspace_id).where(Membership.user_id == user_id)
                )
            )
            for workspace_id in workspace_ids:
                await self._seed_ready_llm_in_session(session, workspace_id)
            await session.commit()

    async def seed_ready_llm(self, workspace_id: str) -> None:
        """使一个工作区使用确定性提供者执行就绪。"""
        async with self.maker() as session:
            await self._seed_ready_llm_in_session(session, workspace_id)
            await session.commit()

    @staticmethod
    async def _seed_ready_llm_in_session(session: AsyncSession, workspace_id: str) -> None:
        config = await session.scalar(
            select(LLMConfig).where(
                LLMConfig.workspace_id == workspace_id,
                LLMConfig.is_active.is_(True),
            )
        )
        if config is None:
            session.add(
                LLMConfig(
                    workspace_id=workspace_id,
                    provider="mock",
                    model="mock-1",
                    config_json={},
                    is_active=True,
                    last_validated_at=datetime.now(UTC),
                )
            )
        elif config.last_validated_at is None:
            config.last_validated_at = datetime.now(UTC)

    async def seed_user(self, *, email: str, name: str = "Test User") -> User:
        """插入一个 User 行并返回它（分离的；可用于身份验证覆盖）。"""
        async with self.maker() as session:
            user = User(
                id=uuid.uuid4(),
                email=email,
                hashed_password="x",  # 测试用例占位符，非真实凭证
                is_active=True,
                is_superuser=False,
                is_verified=True,
                name=name,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
        return user

    async def seed_workspace(self, *, slug: str, name: str) -> Workspace:
        """插入一个 Workspace 行并返回它（分离的）。"""
        async with self.maker() as session:
            ws = Workspace(slug=slug, name=name)
            session.add(ws)
            await session.commit()
            await session.refresh(ws)
        return ws

    async def seed_membership(
        self, *, workspace_id: str, user_id: uuid.UUID, role: Role = Role.QA
    ) -> None:
        """将 ``user_id`` 与 ``workspace_id`` 关联起来。"""
        async with self.maker() as session:
            session.add(Membership(workspace_id=workspace_id, user_id=user_id, role=role))
            await session.commit()

    async def member_workspace(
        self, user: User, *, slug: str, name: str | None = None, role: Role = Role.QA
    ) -> Workspace:
        """在一个调用中为 ``user`` 创建一个工作区 + 一个会员资格。"""
        ws = await self.seed_workspace(slug=slug, name=name or slug)
        await self.seed_membership(workspace_id=ws.id, user_id=user.id, role=role)
        return ws

    async def add_all(self, rows: Sequence[Base]) -> None:
        """持久化任意 ORM 行（提交），用于每个测试的 fixtures。"""
        async with self.maker() as session:
            session.add_all(rows)
            await session.commit()
