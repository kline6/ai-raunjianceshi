"""FastAPI-Users 的数据库接线。

提供绑定到已配置数据库 URL 的会话工厂，以及 ``get_user_db`` 依赖，为认证管理器产出 SQLAlchemyUserDatabase。
"""

import uuid
from collections.abc import AsyncIterator

from fastapi import Depends
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from divine_db.models.user import OAuthAccount, User

from divine_api.settings import get_settings

_settings = get_settings()

engine = create_async_engine(_settings.database_url, future=True, pool_pre_ping=True)
async_session_maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_async_session() -> AsyncIterator[AsyncSession]:
    """产出作用于当前请求的异步 SQLAlchemy 会话。"""
    async with async_session_maker() as session:
        yield session


async def get_user_db(
    session: AsyncSession = Depends(get_async_session),  # noqa: B008 —— FastAPI 依赖注入惯用法
) -> AsyncIterator[SQLAlchemyUserDatabase[User, uuid.UUID]]:
    """产出绑定 User + OAuthAccount 的 FastAPI-Users SQLAlchemy 适配器。"""
    yield SQLAlchemyUserDatabase(session, User, OAuthAccount)
