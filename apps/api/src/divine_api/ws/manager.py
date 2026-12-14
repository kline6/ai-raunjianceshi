"""WebSocket 连接管理器 + Redis pub/sub 桥。

每个 FastAPI 应用一个 ``WsConnectionManager``（挂在 ``app.state.ws_manager`` 上）。
它持有：

* 活动 :class:`WsConnection` 对象的集合，以不透明的 ``int`` id 为键。
* 一个 ``channel -> {connection_id}`` 索引，使 ``run:abc`` 上的 Redis 消息可以
  扇出给订阅了 ``run:abc`` 的每个客户端。
* 单个 :class:`redis.asyncio.client.PubSub`，由一个后台任务消费
  ——该任务取出消息并分发给每个感兴趣的 ``WsConnection``。

并发：簿记（``_connections`` / ``_channel_listeners``）由 ``_lock`` 保护，
使 subscribe / unsubscribe / disconnect 不会与 pub/sub 监听器竞态。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections import defaultdict
from typing import TYPE_CHECKING

import structlog

if TYPE_CHECKING:
    from fastapi import WebSocket
    from redis.asyncio.client import PubSub, Redis

log = structlog.get_logger(__name__)


class WsConnection:
    """一个已认证的 WebSocket 客户端 + 它订阅的频道。"""

    __slots__ = ("channels", "user_id", "ws")

    def __init__(self, ws: WebSocket, user_id: str) -> None:
        self.ws = ws
        self.user_id = user_id
        self.channels: set[str] = set()


class WsConnectionManager:
    """跟踪活动 WebSocket 连接，并把 Redis pub/sub 桥接给它们。"""

    def __init__(self, redis_client: Redis) -> None:
        self.redis = redis_client
        self._connections: dict[int, WsConnection] = {}
        self._channel_listeners: dict[str, set[int]] = defaultdict(set)
        self._listener_task: asyncio.Task[None] | None = None
        self._pubsub: PubSub | None = None
        self._lock = asyncio.Lock()
        self._started = False
        # 任何订阅之前调用 ``get_message``，``redis.asyncio`` 都会抛错
        # ——监听器用这个事件空转等待，直到第一个
        # 订阅落地。
        self._has_subscription = asyncio.Event()

    # -- 生命周期 ---------------------------------------------------------

    async def start(self) -> None:
        """打开共享的 :class:`PubSub` 并启动后台分发器。"""
        if self._started:
            return
        self._pubsub = self.redis.pubsub()
        self._listener_task = asyncio.create_task(self._listen(), name="ws-pubsub-listener")
        self._started = True

    async def stop(self) -> None:
        """取消分发器并关闭共享的 :class:`PubSub`。"""
        if not self._started:
            return
        if self._listener_task is not None:
            self._listener_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._listener_task
            self._listener_task = None
        if self._pubsub is not None:
            with contextlib.suppress(Exception):
                await self._pubsub.aclose()  # type: ignore[no-untyped-call]
            self._pubsub = None
        self._started = False
        self._connections.clear()
        self._channel_listeners.clear()
        self._has_subscription.clear()

    # -- 连接记录维护 -------------------------------------------

    async def add(self, conn: WsConnection) -> int:
        """注册 ``conn``；返回其管理器内部的不透明 id。"""
        cid = id(conn)
        async with self._lock:
            self._connections[cid] = conn
        return cid

    async def remove(self, conn: WsConnection) -> None:
        """注销 ``conn`` 并让它从加入过的每个频道退订。

        同时让共享 :class:`PubSub` 退订任何已无监听者的频道——
        否则死频道会永久泄漏。
        """
        cid = id(conn)
        async with self._lock:
            self._connections.pop(cid, None)
            for channel in list(conn.channels):
                listeners = self._channel_listeners.get(channel)
                if listeners is None:
                    continue
                listeners.discard(cid)
                if not listeners:
                    self._channel_listeners.pop(channel, None)
                    if self._pubsub is not None:
                        with contextlib.suppress(Exception):
                            await self._pubsub.unsubscribe(channel)
            conn.channels.clear()
            if not self._channel_listeners:
                self._has_subscription.clear()

    # -- 订阅管理 ------------------------------------------

    async def subscribe(self, conn: WsConnection, channel: str) -> None:
        """让 ``conn`` 订阅 ``channel``（幂等）。"""
        async with self._lock:
            already_subscribed = bool(self._channel_listeners.get(channel))
            self._channel_listeners[channel].add(id(conn))
            conn.channels.add(channel)
            if not already_subscribed and self._pubsub is not None:
                await self._pubsub.subscribe(channel)
            # 一旦至少有一个频道存活，就唤醒监听循环；在此之前
            # ``redis.asyncio`` 的 PubSub 在 ``get_message`` 时会抛错。
            self._has_subscription.set()

    async def unsubscribe(self, conn: WsConnection, channel: str) -> None:
        """让 ``conn`` 从 ``channel`` 退订（未订阅时为空操作）。"""
        async with self._lock:
            listeners = self._channel_listeners.get(channel)
            if listeners is None:
                conn.channels.discard(channel)
                return
            listeners.discard(id(conn))
            conn.channels.discard(channel)
            if not listeners:
                self._channel_listeners.pop(channel, None)
                if self._pubsub is not None:
                    with contextlib.suppress(Exception):
                        await self._pubsub.unsubscribe(channel)
            if not self._channel_listeners:
                self._has_subscription.clear()

    # -- 监听器 ----------------------------------------------------------

    async def _listen(self) -> None:
        """把共享 :class:`PubSub` 的消息泵给感兴趣的连接。

        ``get_message`` 配一个较小的 ``timeout``，让任务能在两次轮询之间
        察觉取消；更长的超时会让 ``stop()`` 无法及时返回。
        轮询以 :attr:`_has_subscription` 为前置条件，因为
        任何订阅之前调用 :meth:`PubSub.get_message` 会抛
        ``RuntimeError("pubsub connection not set")``——因此监听器在第一个
        ``subscribe`` 落地前以低成本空转。
        """
        assert self._pubsub is not None  # 由 start() 设置
        while True:
            try:
                await self._has_subscription.wait()
            except asyncio.CancelledError:
                return
            try:
                msg = await self._pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            except asyncio.CancelledError:
                return
            except Exception:  # pragma: no cover - 只记录日志，从不抛出
                log.exception("ws.pubsub.read_failed")
                await asyncio.sleep(0.1)
                continue
            if msg is None:
                continue
            channel_raw = msg.get("channel")
            data_raw = msg.get("data")
            if channel_raw is None or data_raw is None:
                continue
            channel = channel_raw.decode() if isinstance(channel_raw, bytes) else str(channel_raw)
            data = data_raw.decode() if isinstance(data_raw, bytes) else str(data_raw)
            await self._dispatch(channel, data)

    async def _dispatch(self, channel: str, data: str) -> None:
        """把 ``data`` 发送给订阅了 ``channel`` 的每个连接。

        尽可能把 ``data`` 解析为 JSON，并把它包进信封
        ``{"type": "event", "topic": ..., "event": ..., "payload": ...}``。若载荷
        不是 JSON 对象（原始字符串、格式错误的 JSON），则原样作为 ``payload``
        转发，使生产方保留完全自由。
        """
        async with self._lock:
            listener_ids = list(self._channel_listeners.get(channel, set()))
            connections = [
                self._connections[cid] for cid in listener_ids if cid in self._connections
            ]

        if not connections:
            return

        envelope = _build_envelope(channel, data)
        text = json.dumps(envelope, separators=(",", ":"))

        for conn in connections:
            try:
                await conn.ws.send_text(text)
            except Exception:  # pragma: no cover - 记录日志，在下次断开时移除
                log.warning("ws.send.failed", channel=channel, user_id=conn.user_id)


def _build_envelope(channel: str, data: str) -> dict[str, object]:
    """把原始 Redis 载荷包装成 ``ServerEvent`` 的形状。

    分发器不直接 import :class:`ServerEvent`，因为那会让
    每条消息的 Pydantic 校验成本翻倍。测试里会断言这个形状，
    从而保证两者始终同步。
    """
    try:
        parsed = json.loads(data)
    except (json.JSONDecodeError, TypeError):
        return {"type": "event", "topic": channel, "event": "raw", "payload": {"data": data}}
    if not isinstance(parsed, dict):
        return {"type": "event", "topic": channel, "event": "raw", "payload": {"data": parsed}}
    event_name = parsed.get("event")
    payload = parsed.get("data", parsed.get("payload", {}))
    if not isinstance(payload, dict):
        payload = {"data": payload}
    return {
        "type": "event",
        "topic": channel,
        "event": str(event_name) if isinstance(event_name, str) else "message",
        "payload": payload,
    }
