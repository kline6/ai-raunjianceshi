"""把 ``{event, data}`` 信封发布到 Redis pub/sub 频道的轻量辅助函数。

包装 :data:`Request.app.state.ws_redis`（即 WS 网关消费的同一个进程内 /
fakeredis / 真实 :class:`redis.asyncio.Redis`）。服务层代码
调用 :func:`publish_event`，把任意 ``{event, data}`` 载荷扇出给
``workspace:<wsId>``（或其他任何主题）上的每个订阅者——连接
管理器（``WsConnectionManager._listen``）已经在客户端侧构建好了
``{type:"event", topic, event, payload}`` 信封。

当 ``ws_redis`` 未配置时，该辅助函数刻意成为空操作（没有 Redis 的开发
会话、不关心旁路事件的单元测试）。它还会吞掉瞬时的发布错误，
使不稳定的 pub/sub 不会拖垮面向用户的写入——触发到这里时
持久化状态早已提交。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Protocol

import structlog

if TYPE_CHECKING:
    from fastapi import Request

log = structlog.get_logger(__name__)


class _PublishCapable(Protocol):
    """``WsConnectionManager`` 所用 redis 客户端必须满足的最小接口面。

    :class:`redis.asyncio.Redis` 与 :class:`fakeredis.aioredis.FakeRedis` 都
    提供 ``async def publish(channel, message)``；声明该 Protocol
    让辅助函数保持鸭子类型，而不把可选的 redis 依赖拖进
    每个使用方的 import 图。
    """

    async def publish(self, channel: str, message: str | bytes) -> int: ...


async def publish_event(
    request: Request,
    *,
    topic: str,
    event: str,
    data: dict[str, object],
) -> None:
    """经应用 Redis 把 ``{"event": ..., "data": ...}`` JSON 发布到 ``topic``。

    查找 ``request.app.state.ws_redis``；若不存在或不暴露
    异步 ``publish``（无 Redis 的 CI、``DIVINE_REDIS_URL=memory://`` 的开发环境），
    则静默返回。处理器**不会**吞掉编码错误——
    它只捕获运行期的发布失败，使不稳定的 redis 无法让面向用户的
    写入变成 500。
    """
    redis = getattr(request.app.state, "ws_redis", None)
    if redis is None or not hasattr(redis, "publish"):
        return
    payload = json.dumps({"event": event, "data": data}, separators=(",", ":"))
    try:
        await redis.publish(topic, payload)
    except Exception:  # pragma: no cover — 只记录日志，从不抛出
        log.warning("ws.publish.failed", topic=topic, event=event)
