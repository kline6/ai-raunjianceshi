"""``PATCH /users/me`` — 自助服务更改显示名称。

``UserUpdate`` (FastAPI-Users) 暴露了 ``name`` 之外的字段，包括标准的
email/密码字段；其他角色/权限的变更超出了本测试的范围，已在 ``test_m1e_passwords.py`` 中涵盖。

FastAPI-Users 的 ``/users/me`` 路由在 ``get_users_router`` 内部构建了自己的 ``current_user``
依赖闭包（参见 ``fastapi_users.router.users``），不同于其他Divine路由依赖的 ``current_active_user`` 单例。
因此，通过 ``api_db.client()`` 覆盖该单例（在整个项目中使用的Task 7模式）并不会认证这些路由 —— 实际的cookie登录是必需的。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from api_harness import ApiDb
from asgi_lifespan import LifespanManager
from divine_api.auth.db import get_async_session
from divine_api.main import create_app
from divine_db.base import Base
from divine_db.models.audit import AuditLog
from divine_db.models.user import User
from fastapi_users.password import PasswordHelper
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@asynccontextmanager
async def _logged_in_client(
    api_db: ApiDb, *, email: str, password: str
) -> AsyncIterator[AsyncClient]:
    """实际cookie登录：实际演练FastAPI-Users认证依赖。"""
    app = create_app()

    async def _override_session() -> AsyncIterator[object]:
        async with api_db.maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            login = await client.post(
                "/auth/cookie/login", data={"username": email, "password": password}
            )
            assert login.status_code == 204, login.text
            yield client


@pytest.mark.asyncio
async def test_user_can_rename_self(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="rename@example.com", name="Old Name")
    async with api_db.maker() as session:
        db_user = await session.get(User, user.id)
        assert db_user is not None
        db_user.hashed_password = PasswordHelper().hash("correct-password")
        await session.commit()

    async with _logged_in_client(
        api_db, email="rename@example.com", password="correct-password"
    ) as c:
        resp = await c.patch("/users/me", json={"name": "New Name"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["name"] == "New Name"

        me = await c.get("/api/v1/auth/me")
        assert me.json()["name"] == "New Name"


@pytest.mark.asyncio
async def test_rename_rejects_empty_name(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="rename-empty@example.com", name="Kept Name")
    async with api_db.maker() as session:
        db_user = await session.get(User, user.id)
        assert db_user is not None
        db_user.hashed_password = PasswordHelper().hash("correct-password")
        await session.commit()

    async with _logged_in_client(
        api_db, email="rename-empty@example.com", password="correct-password"
    ) as c:
        resp = await c.patch("/users/me", json={"name": ""})
        assert resp.status_code == 422

        me = await c.get("/api/v1/auth/me")
        assert me.json()["name"] == "Kept Name"


@pytest.mark.asyncio
async def test_rename_unauthenticated_is_401(api_db: ApiDb) -> None:
    async with api_db.client(None) as c:
        resp = await c.patch("/users/me", json={"name": "Nope"})
        assert resp.status_code == 401


@pytest_asyncio.fixture
async def sqlite_profile_db() -> AsyncIterator[ApiDb]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection: DBAPIConnection, _: object) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        yield ApiDb(maker=async_sessionmaker(engine, expire_on_commit=False))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("membership_count", [0, 2])
async def test_profile_rename_is_account_scoped(
    sqlite_profile_db: ApiDb, membership_count: int
) -> None:
    profile_db = sqlite_profile_db
    email = "profile-rename@example.com"
    password = "test-password"
    actor = await profile_db.seed_user(email=email, name="Original name")
    unrelated = await profile_db.seed_workspace(slug="unrelated", name="Unrelated workspace")
    for index in range(membership_count):
        await profile_db.member_workspace(actor, slug=f"profile-{index}")
    async with profile_db.maker() as session:
        db_user = await session.get(User, actor.id)
        assert db_user is not None
        db_user.hashed_password = PasswordHelper().hash(password)
        await session.commit()

    async with _logged_in_client(profile_db, email=email, password=password) as c:
        original = (await c.get("/api/v1/auth/me")).json()
        assert len(original["memberships"]) == membership_count
        response = await c.patch(
            "/api/v1/auth/me",
            headers={"X-Workspace-ID": unrelated.id},
            json={"name": "  新显示名  "},
        )
        assert response.status_code == 200, response.text
        expected = {**original, "name": "新显示名"}
        assert response.json() == expected
        assert (await c.get("/api/v1/auth/me")).json() == expected

        unchanged = await c.patch("/api/v1/auth/me", json={"name": "新显示名"})
        assert unchanged.status_code == 200
        assert unchanged.json() == expected
        assert (await c.patch("/api/v1/auth/me", json={"name": "  "})).status_code == 422

    async with profile_db.maker() as session:
        persisted = await session.get(User, actor.id)
        assert persisted is not None and persisted.name == "新显示名"
        logs = (
            await session.scalars(select(AuditLog).where(AuditLog.action == "user.rename"))
        ).all()
        assert len(logs) == 1
        assert logs[0].workspace_id is None
        assert logs[0].user_id == actor.id
        assert logs[0].resource_type == "user"
        assert logs[0].resource_id == str(actor.id)
        assert logs[0].metadata_json == {"old_name": "Original name", "new_name": "新显示名"}
