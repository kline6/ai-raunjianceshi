"""断言中间件在路由之前绑定 per-request :data:`audit_ctx` 的值，包括客户端 IP、用户代理和 ``X-Workspace-Id`` 头。这一层中 ``user_id`` 为 ``None`` 是有意为之（认证是路由依赖，在中间件之后运行 —— 请参阅中间件模块的 docstring）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from divine_api.main import create_app
from divine_db.audit import AuditContext, audit_ctx


@pytest_asyncio.fixture
async def echo_client() -> AsyncIterator[AsyncClient]:
    """M3a: 包含额外路由的 App，该路由将绑定的审计上下文以 JSON 格式回显。"""
    app = create_app()

    @app.get("/_test/audit-ctx")
    async def _echo() -> dict[str, str | None]:
        ctx: AuditContext | None = audit_ctx.get()
        assert ctx is not None, "middleware must bind audit_ctx for every request"
        return {
            "user_id": ctx.user_id,
            "workspace_id": ctx.workspace_id,
            "ip_address": ctx.ip_address,
            "user_agent": ctx.user_agent,
        }

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


@pytest.mark.asyncio
async def test_audit_middleware_sets_context_from_headers(echo_client: AsyncClient) -> None:
    response = await echo_client.get(
        "/_test/audit-ctx",
        headers={"X-Workspace-Id": "ws_x", "User-Agent": "smoke-agent/1.0"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["workspace_id"] == "ws_x"
    assert body["user_agent"] == "smoke-agent/1.0"
    assert body["ip_address"] is not None  # ASGITransport 供应客户端主机
    assert body["user_id"] is None  # M1a: 在服务层中稍后设置


@pytest.mark.asyncio
async def test_audit_middleware_resets_context_after_request(echo_client: AsyncClient) -> None:
    # 请求完成后，必须将 ContextVar 重置回 None，以确保不会在同一个 worker 处理的请求之间泄露归属信息。
    # M2a: 测试 :class:`AuditContextMiddleware` 的 HTTP 层行为 (任务 6.6)。
    await echo_client.get("/_test/audit-ctx", headers={"X-Workspace-Id": "ws_x"})
    assert audit_ctx.get() is None
