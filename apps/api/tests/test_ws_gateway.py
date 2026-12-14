# mypy: warn_unused_ignores=False
"""任务 14 — WebSocket 网关测试。

使用 Starlette 的 :class:`TestClient`（同步）—— 其 WebSocket 辅助程序通过一个由 `anyio.from_thread` 门户驱动的 ASGI 应用，这对我们异步处理程序来说正好合适。在生命周期运行前，`app.state.ws_redis` 注入了一个 `fakeredis.aioredis.FakeRedis`，因此连接管理器可以在进程中启动一个发布/订阅代理（不需要真正的 Redis）。

整个流程进行了认证验证：我们通过相同的 :class:`JWTStrategy` 生成了一个真实的 FastAPI-Users JWT，该 JWT 由 WebSocket 处理程序验证，同时在 api-db 框架中初始化了一个 User 行，使得令牌可以解析为一个活跃的用户。

发布注意事项：`fakeredis.aioredis.FakeRedis` 将其内部的 asyncio 队列绑定到首次使用它的事件循环，因此我们不能在工作线程中重用 fixture 的客户端（否则会因“绑定到不同的事件循环”而崩溃）。`_RedisBundle` 辅助程序为每次发布启动一个全新的客户端，该客户端与同一个 :class:`FakeServer` 通信—— WebSocket 桥接仍然通过共享的内存服务器接收消息。

文件级别的 `warn_unused_ignores=False` 允许在本地 mypy 运行（其中 fakeredis 提供了 stubs）和预提交钩子（其中 fakeredis 不在 `additional_dependencies` 中且需要忽略）下，`fakeredis` 调用站点上的少数 `# type: ignore` 抑制生效。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, cast

import fakeredis
import fakeredis.aioredis
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect
from divine_api.auth.db import get_async_session
from divine_api.auth.manager import get_jwt_strategy
from divine_api.main import create_app
from divine_api.routers.ws import WS_CLOSE_AUTH

if TYPE_CHECKING:
    from api_harness import ApiDb
    from fastapi import FastAPI


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _mint_token(user_id: str) -> str:
    """构建一个具有与 WebSocket 处理程序解码相同的受众的 JWT."""
    strategy = get_jwt_strategy()
    return await strategy.write_token(_TokenSubject(user_id))  # type: ignore[arg-type]


class _TokenSubject:
    """``JWTStrategy.write_token`` 的最小鸭子类型（只读取 ``.id``）。"""

    def __init__(self, user_id: str) -> None:
        self.id = user_id


class _RedisBundle:
    """每个测试的 fakeredis 客户端 + 其背后的服务器。

    通过 :meth:`publish_on_thread` 进行测试发布，这样发布会在一个带有自己事件循环的工作者线程上运行 —— fakeredis 在首次使用时会将异步客户端绑定到该循环。每次发布都会使用一个新的客户端（共享同一个内存中的 :class:`FakeServer`），将消息路由到应用循环的 PubSub 中，而不会跨循环传递。

    未使用数据类且无字段注解，因为 `fakeredis` 的类型提示在 `pre-commit mypy` 检查中不可见（它不会将 `fakeredis` 拉入 `additional_dependencies`），否则会对每个引用产生 `no-any-unimported` 错误。运行时类型为 :class:`fakeredis.aioredis.FakeRedis` 和 :class:`fakeredis.FakeServer`。
    """

    def __init__(self, client: object, server: object) -> None:
        self.client = client
        self.server = server

    def publish_on_thread(self, channel: str, payload: str) -> None:
        """在工作线程中将 ``payload`` 发布到 ``channel``."""
        server = self.server

        def _run_publish() -> None:
            async def _publish() -> None:
                pub = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)  # type: ignore[arg-type, no-any-unimported]
                try:
                    await pub.publish(channel, payload)
                finally:
                    await pub.aclose()

            asyncio.run(_publish())

        t = threading.Thread(target=_run_publish, daemon=True)
        t.start()
        t.join(timeout=5.0)


def _build_test_app(api_db: ApiDb, bundle: _RedisBundle) -> FastAPI:
    """Wire create_app() 与会话覆盖 + 预注入的 fakeredis."""
    app = create_app()
    app.state.ws_redis = bundle.client

    async def _override_session() -> AsyncIterator[AsyncSession]:
        async with api_db.maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    return app


@contextmanager
def _ws_test_client(app: FastAPI) -> Iterator[TestClient]:
    """Lifespan-wired TestClient（这样WsConnectionManager实际上才会启动）。"""
    with TestClient(app) as client:
        yield client


def _wait_for_event(
    ws: WebSocketTestSession, deadline_sec: float = 5.0
) -> dict[str, object] | None:
    """读取来自 ``ws`` 的帧，直到收到类型为 ``type=event`` 的帧或超时."""
    deadline = time.monotonic() + deadline_sec
    while time.monotonic() < deadline:
        frame = ws.receive_json()
        if isinstance(frame, dict) and frame.get("type") == "event":
            return cast("dict[str, object]", frame)
    return None


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def redis_bundle() -> AsyncIterator[_RedisBundle]:
    """每个测试的内置 Redis，由其自身的 :class:`FakeServer` 支持."""
    server = fakeredis.FakeServer()
    client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    try:
        yield _RedisBundle(client=client, server=server)
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_invalid_token_closes_with_4401(api_db: ApiDb, redis_bundle: _RedisBundle) -> None:
    """无效的 JWT → WS 升级被拒绝，并带有自定义的 4401 关闭代码."""
    app = _build_test_app(api_db, redis_bundle)
    with (
        _ws_test_client(app) as client,
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect("/ws?token=not-a-real-jwt") as ws,
    ):
        ws.receive_text()
    assert exc.value.code == WS_CLOSE_AUTH


@pytest.mark.asyncio
async def test_missing_token_closes_with_4401(api_db: ApiDb, redis_bundle: _RedisBundle) -> None:
    """缺少 ``?token=`` 查询参数 → 同样关闭 4401（非匿名 WS）。"""
    app = _build_test_app(api_db, redis_bundle)
    with (
        _ws_test_client(app) as client,
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect("/ws") as ws,
    ):
        ws.receive_text()
    assert exc.value.code == WS_CLOSE_AUTH


@pytest.mark.asyncio
async def test_valid_token_subscribe_ack(api_db: ApiDb, redis_bundle: _RedisBundle) -> None:
    """有效 JWT → 101 升级；`subscribe` 动作返回一个结构化的确认信息."""
    user = await api_db.seed_user(email="ws-sub@example.com")
    token = await _mint_token(str(user.id))
    app = _build_test_app(api_db, redis_bundle)

    with _ws_test_client(app) as client, client.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text(json.dumps({"action": "subscribe", "topic": "run:42"}))
        ack = ws.receive_json()
    assert ack["type"] == "ack"
    assert ack["action"] == "subscribe"
    assert ack["topic"] == "run:42"


@pytest.mark.asyncio
async def test_ping_pong(api_db: ApiDb, redis_bundle: _RedisBundle) -> None:
    """应用程序级别的 ping 返回一个带类型的 pong."""
    user = await api_db.seed_user(email="ws-ping@example.com")
    token = await _mint_token(str(user.id))
    app = _build_test_app(api_db, redis_bundle)

    with _ws_test_client(app) as client, client.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text(json.dumps({"action": "ping"}))
        pong = ws.receive_json()
    assert pong["type"] == "pong"


@pytest.mark.asyncio
async def test_two_clients_receive_published_event(
    api_db: ApiDb, redis_bundle: _RedisBundle
) -> None:
    """两个客户端订阅了同一个主题，都会收到 Redis 发布的消息."""
    user = await api_db.seed_user(email="ws-fanout@example.com")
    token = await _mint_token(str(user.id))
    app = _build_test_app(api_db, redis_bundle)

    payload = json.dumps({"event": "run.step.log", "data": {"line": "hello"}})

    with (
        _ws_test_client(app) as client,
        client.websocket_connect(f"/ws?token={token}") as a,
        client.websocket_connect(f"/ws?token={token}") as b,
    ):
        for sock in (a, b):
            sock.send_text(json.dumps({"action": "subscribe", "topic": "run:99"}))
            assert sock.receive_json()["type"] == "ack"

        redis_bundle.publish_on_thread("run:99", payload)

        for sock in (a, b):
            event = _wait_for_event(sock)
            assert event is not None, "client did not receive published event"
            assert event["topic"] == "run:99"
            assert event["event"] == "run.step.log"
            assert event["payload"] == {"line": "hello"}


@pytest.mark.asyncio
async def test_unsubscribe_stops_events(api_db: ApiDb, redis_bundle: _RedisBundle) -> None:
    """取消订阅后，后续的发布不会到达客户端."""
    user = await api_db.seed_user(email="ws-unsub@example.com")
    token = await _mint_token(str(user.id))
    app = _build_test_app(api_db, redis_bundle)

    def _payload(line: str) -> str:
        return json.dumps({"event": "run.step.log", "data": {"line": line}})

    with _ws_test_client(app) as client, client.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text(json.dumps({"action": "subscribe", "topic": "run:55"}))
        assert ws.receive_json()["type"] == "ack"

        redis_bundle.publish_on_thread("run:55", _payload("first"))
        first = _wait_for_event(ws)
        assert first is not None
        assert first["payload"] == {"line": "first"}

        ws.send_text(json.dumps({"action": "unsubscribe", "topic": "run:55"}))
        ack = ws.receive_json()
        assert ack["type"] == "ack"
        assert ack["action"] == "unsubscribe"

        # 第二次发布：不应到达。通过在发布之后发送一个ping来验证——如果发布被送达，它会在pong之前到达（有序的WebSocket发送）。
        # 给桥梁一个机会（不）送达，而不要阻塞循环。
        # 允许上下文管理器关闭后运行清理协程。
        redis_bundle.publish_on_thread("run:55", _payload("second"))
        # 注意：没有插入成员资格；用户必须不允许订阅。
        await asyncio.sleep(1.5)
        ws.send_text(json.dumps({"action": "ping"}))

        frames: list[dict[str, object]] = []
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            frame = ws.receive_json()
            frames.append(frame)
            if frame.get("type") == "pong":
                break
        assert any(f.get("type") == "pong" for f in frames)
        assert not any(f.get("type") == "event" for f in frames), (
            f"no event should arrive after unsubscribe; got {frames!r}"
        )


@pytest.mark.asyncio
async def test_disconnect_cleans_up_listeners(api_db: ApiDb, redis_bundle: _RedisBundle) -> None:
    """关闭 WS 会将连接从管理器中移除并释放其通道."""
    user = await api_db.seed_user(email="ws-cleanup@example.com")
    token = await _mint_token(str(user.id))
    app = _build_test_app(api_db, redis_bundle)

    with _ws_test_client(app) as client:
        with client.websocket_connect(f"/ws?token={token}") as ws:
            ws.send_text(json.dumps({"action": "subscribe", "topic": "run:cleanup"}))
            assert ws.receive_json()["type"] == "ack"

            manager = app.state.ws_manager
            assert "run:cleanup" in manager._channel_listeners

        # 连接仍然打开——ping/pong继续有效。
        await asyncio.sleep(0.5)
        manager = app.state.ws_manager
        assert "run:cleanup" not in manager._channel_listeners
        assert manager._connections == {}


@pytest.mark.asyncio
async def test_workspace_topic_requires_membership(
    api_db: ApiDb, redis_bundle: _RedisBundle
) -> None:
    """``workspace:<id>`` 订阅被拒绝，当用户没有成员资格时."""
    user = await api_db.seed_user(email="ws-gate@example.com")
    other_ws = await api_db.seed_workspace(slug="other-ws", name="other")
    # """任务14 — WebSocket网关测试。 使用Starlette的 :class:`TestClient`（同步）——其WebSocket辅助程序通过一个``anyio.from_thread``门户驱动ASGI应用，这个门户对于我们的异步处理器来说工作得很好。在lifespan运行之前，向``app.state.ws_redis``注入一个``fakeredis.aioredis.FakeRedis``，这样连接管理器可以在进程中启动一个发布/订阅代理（不需要真实的Redis）。 端到端地进行身份验证：我们通过相同的 :class:`JWTStrategy`生成一个真实的FastAPI-Users JWT，该JWT被WS处理器验证，同时在api-db框架中填充一个User行，使得令牌可以解析为一个活跃的用户。 发布说明：``fakeredis.aioredis.FakeRedis``将其内部的asyncio队列绑定到首次使用它的事件循环，因此我们不能从工作线程重用fixture的客户端（否则会因为“绑定到不同的事件循环”而崩溃）。_RedisBundle辅助程序为每次发布启动一个全新的客户端，该客户端与同一个后台 :class:`FakeServer`通信——运行在应用循环上的WS桥梁仍然通过共享的内存服务器接收消息。 文件级别的``warn_unused_ignores=False``允许在本地mypy运行（其中fakeredis附带了stub）和预提交钩子（其中fakeredis不在``additional_dependencies``中且需要忽略）下，fakeredis调用点上的少数``# type: ignore``抑制生效。 """
    token = await _mint_token(str(user.id))
    app = _build_test_app(api_db, redis_bundle)

    with _ws_test_client(app) as client, client.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text(json.dumps({"action": "subscribe", "topic": f"workspace:{other_ws.id}"}))
        err = ws.receive_json()
    assert err["type"] == "error"
    assert err["code"] == "workspace_forbidden"


@pytest.mark.asyncio
async def test_workspace_topic_allowed_when_member(
    api_db: ApiDb, redis_bundle: _RedisBundle
) -> None:
    """加入工作区 → ``workspace:<id>`` 订阅接受."""
    user = await api_db.seed_user(email="ws-member@example.com")
    ws_row = await api_db.member_workspace(user, slug="member-ws")
    token = await _mint_token(str(user.id))
    app = _build_test_app(api_db, redis_bundle)

    with _ws_test_client(app) as client, client.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text(json.dumps({"action": "subscribe", "topic": f"workspace:{ws_row.id}"}))
        ack = ws.receive_json()
    assert ack["type"] == "ack"
    assert ack["topic"] == f"workspace:{ws_row.id}"


@pytest.mark.asyncio
async def test_unknown_topic_rejected(api_db: ApiDb, redis_bundle: _RedisBundle) -> None:
    """主题超出文档命名空间时会收到 ``unknown_topic`` 错误."""
    user = await api_db.seed_user(email="ws-unknown@example.com")
    token = await _mint_token(str(user.id))
    app = _build_test_app(api_db, redis_bundle)

    with _ws_test_client(app) as client, client.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text(json.dumps({"action": "subscribe", "topic": "evil:7"}))
        err = ws.receive_json()
    assert err["type"] == "error"
    assert err["code"] == "unknown_topic"


@pytest.mark.asyncio
async def test_invalid_frame_returns_soft_error(api_db: ApiDb, redis_bundle: _RedisBundle) -> None:
    """格式错误的 JSON → 报告软错误 ``invalid_message``，连接保持打开."""
    user = await api_db.seed_user(email="ws-malformed@example.com")
    token = await _mint_token(str(user.id))
    app = _build_test_app(api_db, redis_bundle)

    with _ws_test_client(app) as client, client.websocket_connect(f"/ws?token={token}") as ws:
        ws.send_text("not json")
        err = ws.receive_json()
        assert err["type"] == "error"
        assert err["code"] == "invalid_message"
        # 连接仍然保持打开状态——ping/pong 机制继续有效工作。
        ws.send_text(json.dumps({"action": "ping"}))
        pong = ws.receive_json()
        assert pong["type"] == "pong"
