"""M8a: 基于 Bearer JWT 的认证契约测试。"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_api.auth.manager import get_jwt_strategy

if TYPE_CHECKING:
    from api_harness import ApiDb


@pytest.mark.asyncio
async def test_auth_me_accepts_authorization_bearer_jwt(api_db: ApiDb) -> None:
    """使用 FastAPI-Users JWT 在 Authorization header 中进行 web/API 调用的身份验证。"""
    user = await api_db.seed_user(email="bearer-user@divine.local", name="Bearer User")
    await api_db.member_workspace(user, slug="bearer-ws", name="Bearer Workspace")
    token = await get_jwt_strategy().write_token(user)

    async with api_db.client(None) as client:
        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["email"] == "bearer-user@divine.local"
    assert body["memberships"][0]["workspace"]["slug"] == "bearer-ws"
