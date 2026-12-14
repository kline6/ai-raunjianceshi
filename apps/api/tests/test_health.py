"""健康端点合约测试。"""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_health_returns_ok(client: AsyncClient) -> None:
    """GET /health 返回 200 + 标准化负载。"""
    response = await client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload == {"status": "ok", "service": "api", "version": "0.1.0"}
