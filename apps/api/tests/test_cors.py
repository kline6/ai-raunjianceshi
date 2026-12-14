"""CORS 中间件合约测试。"""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_cors_allows_web_origin(client: AsyncClient) -> None:
    """来自 Web 源的预检/简单请求会收到 ACAO 头部."""
    response = await client.get(
        "/capabilities",
        headers={"Origin": "http://localhost:3000"},
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert response.headers.get("access-control-allow-credentials") == "true"
