"""M4a: 认证路由的契约测试。"""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_users_me_unauthenticated_returns_401(client: AsyncClient) -> None:
    """M5a: 未携带认证 cookie 的 GET /users/me 必须返回 401。"""
    response = await client.get("/users/me")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_google_authorize_returns_redirect(client: AsyncClient) -> None:
    """M6a: GET /auth/google/authorize 必须返回 Google 授权 URL。"""
    response = await client.get("/auth/google/authorize")
    assert response.status_code == 200
    payload = response.json()
    assert "authorization_url" in payload
    assert "accounts.google.com" in payload["authorization_url"]


@pytest.mark.asyncio
async def test_public_register_is_disabled(client: AsyncClient) -> None:
    """M7a: M1e 是专属邀请制的；公共自我注册不得挂载。"""
    response = await client.post(
        "/auth/register",
        json={
            "email": "new@example.com",
            "password": "secret123",
            "name": "New User",
        },
    )
    assert response.status_code == 404
