"""针对不同受众的速率限制测试（任务12，docs/API.md §5）。

中间件对每个请求应用slowapi的`default_limits`，键为`_audience_key`（Bearer / cookie会话 / 客户端IP）。这些测试将验证以下内容：

1. 低于阈值的突发请求通过（无虚假429响应）。
2. 超过阈值返回429，并带有`Retry-After`头部（slowapi默认行为）。
3. 不同受众映射到不同的桶——耗尽用户A不会影响用户B。
4. 同一连接从cookie切换到Bearer会切换桶，并保持预留空间。

生产默认值（每分钟600次）在单元测试中耗尽速度较慢，因此每个测试在`create_app`运行前都会打桩`divine_api.middleware.ratelimit.build_limiter`，以确保FastAPI工厂安装一个预算紧缩的速率限制器。`memory://`存储在整个测试中使用——未来可以使用fakeredis进行特定于Redis的测试，但slowapi通过`limits`库以相同方式处理两个后端，因此内存存储在此处是自然选择。

测试使用`GET /capabilities`（而非`/health`）作为探测端点，因为存活探测不受速率限制限制（问题I1）——`/capabilities`是唯一一个仍受限制的无认证、无数据库端点。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from divine_api.main import create_app
from divine_api.middleware import ratelimit as ratelimit_module


def _install_tight_limiter(monkeypatch: pytest.MonkeyPatch, *, limit: str) -> None:
    """打桩`build_limiter`，以便后续的`create_app`获取一个紧缩的限制。

    同时打桩源模块和`divine_api.main`（后者将符号导入其自身命名空间）。必须在`create_app`之前调用。
    """
    real_build = ratelimit_module.build_limiter

    def _build_tight() -> object:
        return real_build(storage_uri="memory://", default_limits=[limit])

    monkeypatch.setattr(ratelimit_module, "build_limiter", _build_tight)
    import divine_api.main as main_module

    monkeypatch.setattr(main_module, "build_limiter", _build_tight)


@pytest_asyncio.fixture
async def make_app() -> AsyncIterator[Callable[[], Awaitable[ASGITransport]]]:
    """生成一个工厂，该工厂按需构建并启动一个新应用。

    调用者首先打桩`build_limiter`，然后调用工厂；这确保每个测试的速率限制器在猴子补丁生效后构建。该fixture跟踪生命周期管理器和客户端，确保无论测试以何种方式退出，它们都会在清理时关闭。
    """
    managers: list[LifespanManager] = []
    clients: list[AsyncClient] = []

    async def _factory() -> ASGITransport:
        app = create_app()
        manager = LifespanManager(app)
        await manager.__aenter__()
        managers.append(manager)
        return ASGITransport(app=app)

    try:
        yield _factory
    finally:
        for c in clients:
            await c.aclose()
        for m in reversed(managers):
            await m.__aexit__(None, None, None)


def _new_client(
    transport: ASGITransport,
    *,
    cookies: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> AsyncClient:
    """构造一个指向进程内 ASGI 传输的 ``AsyncClient``。"""
    return AsyncClient(
        transport=transport,
        base_url="http://test",
        cookies=cookies,
        headers=headers,
    )


@pytest.mark.asyncio
async def test_ratelimit_under_threshold_passes(
    monkeypatch: pytest.MonkeyPatch,
    make_app: Callable[[], Awaitable[ASGITransport]],
) -> None:
    """在每分钟200次的限制下发送100次请求，所有请求均返回200状态码."""
    _install_tight_limiter(monkeypatch, limit="200/minute")
    transport = await make_app()
    async with _new_client(transport) as client:
        for _ in range(100):
            response = await client.get("/capabilities")
            assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_ratelimit_over_threshold_429(
    monkeypatch: pytest.MonkeyPatch,
    make_app: Callable[[], Awaitable[ASGITransport]],
) -> None:
    """第 (limit+1) 个请求返回 429，并带有 Retry-After 头。"""
    _install_tight_limiter(monkeypatch, limit="5/minute")
    transport = await make_app()
    async with _new_client(transport) as client:
        # 第6个请求触发了限制。
        for _ in range(5):
            ok = await client.get("/capabilities")
            assert ok.status_code == 200, ok.text

        # 用户B从一个干净的桶开始——不同的cookie哈希到不同的`_audience_key`（"user:<sha256(cookie)[:16]>")，因此限制是独立的。
        blocked = await client.get("/capabilities")
        assert blocked.status_code == 429, blocked.text
        header_keys = {h.lower() for h in blocked.headers}
        assert "retry-after" in header_keys, dict(blocked.headers)


@pytest.mark.asyncio
async def test_ratelimit_different_users_separate_buckets(
    monkeypatch: pytest.MonkeyPatch,
    make_app: Callable[[], Awaitable[ASGITransport]],
) -> None:
    """耗尽用户 A 的桶不应影响用户 B 的桶。"""
    _install_tight_limiter(monkeypatch, limit="3/minute")
    transport = await make_app()

    cookies_a = {"divine_session": "session-token-for-zhangmin"}
    cookies_b = {"divine_session": "session-token-for-lilei"}

    async with _new_client(transport, cookies=cookies_a) as client_a:
        for _ in range(3):
            ok = await client_a.get("/capabilities")
            assert ok.status_code == 200, ok.text
        blocked = await client_a.get("/capabilities")
        assert blocked.status_code == 429, blocked.text

    # Cookie受众：消耗预算。
    # `_audience_key` ("user:<sha256(cookie)[:16]>")，因此限制是独立的。
    async with _new_client(transport, cookies=cookies_b) as client_b:
        for _ in range(3):
            ok = await client_b.get("/capabilities")
            assert ok.status_code == 200, ok.text


@pytest.mark.asyncio
async def test_ratelimit_bearer_higher_threshold(
    monkeypatch: pytest.MonkeyPatch,
    make_app: Callable[[], Awaitable[ASGITransport]],
) -> None:
    """Bearer-token 客户端和 cookie 客户端会散列到不同的 bucket。

    今天，默认配额对两个受众来说是相同的（单一的 ``default_limits``）。针对受众分层的配额（Bearer 为每分钟 1000 次）会在 SDK 端点到达 M4 时作为每条路由的覆盖配额落地。此测试夯实了基础：键控方案已经将 Bearer 和 cookie 分开存入不同的 bucket，因此 cookie 受众耗尽不会阻止同一连接上的 Bearer 认证 SDK 调用者。
    """
    _install_tight_limiter(monkeypatch, limit="2/minute")
    transport = await make_app()

    # Cookie audience: 烧掉预算。
    async with _new_client(transport, cookies={"divine_session": "browser-x"}) as cookie_client:
        for _ in range(2):
            ok = await cookie_client.get("/capabilities")
            assert ok.status_code == 200, ok.text
        blocked = await cookie_client.get("/capabilities")
        assert blocked.status_code == 429, blocked.text

    # Bearer audience: ``token:<hash>`` 鉴权令牌与用户桶独立。
    bearer_headers = {"Authorization": "Bearer suit_carlos_sdk_token"}
    async with _new_client(transport, headers=bearer_headers) as bearer_client:
        for _ in range(2):
            ok = await bearer_client.get("/capabilities")
            assert ok.status_code == 200, ok.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exempt_path",
    ["/health", "/capabilities/health", "/metrics", "/openapi.json", "/docs"],
    ids=["health", "capabilities-health", "metrics", "openapi", "docs"],
)
async def test_ratelimit_exempts_anonymous_routes(
    monkeypatch: pytest.MonkeyPatch,
    make_app: Callable[[], Awaitable[ASGITransport]],
    exempt_path: str,
) -> None:
    """探测 / docs / metrics 路由必须不消耗匿名桶（问题 I1）。

    安装一个严格的每 3 分钟限制器，然后用远超该预算的方式猛烈测试豁免路径 —— 每个响应都必须返回非 429 状态码（处理程序返回 200；`/openapi.json` 返回 200；`/docs` 返回 200）。否则，与 Prometheus 抓取程序 + k8s 探针共享匿名桶会导致合法匿名调用者受到拒绝服务攻击。
    """
    _install_tight_limiter(monkeypatch, limit="3/minute")
    transport = await make_app()
    async with _new_client(transport) as client:
        for _ in range(20):  # 超过每分钟 3 次的限制
            resp = await client.get(exempt_path)
            assert resp.status_code != 429, (
                f"{exempt_path} should be exempt but returned 429 (headers={dict(resp.headers)})"
            )
            assert resp.status_code < 500, f"{exempt_path} unexpected {resp.status_code}"


@pytest.mark.asyncio
async def test_cors_preflight_not_rate_limited(
    monkeypatch: pytest.MonkeyPatch,
    make_app: Callable[[], Awaitable[ASGITransport]],
) -> None:
    """OPTIONS 预检必须在 CORS 之前短路，而不是 limiter（问题 I2）。

    在外层使用 CORS 中间件时，OPTIONS 响应由 Starlette 的 ``CORSMiddleware`` 生成，而不会调用速率限制器；因此，匿名 IP 的桶在实际请求中保持完整。我们以每分钟 2 次的紧限发送 20 次预检，并验证每个响应都携带标准 ACAO 头（即 CORS 处理了它），并且从不返回 429 状态码。
    """
    _install_tight_limiter(monkeypatch, limit="2/minute")
    transport = await make_app()
    preflight_headers = {
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "GET",
    }
    async with _new_client(transport) as client:
        for _ in range(20):
            resp = await client.options("/capabilities", headers=preflight_headers)
            assert resp.status_code != 429, dict(resp.headers)
            assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
