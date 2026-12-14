"""客户端/服务端 WebSocket 消息的类型化 Pydantic 模型。

客户端 → 服务端：
  * ``ClientSubscribe``（``{"action": "subscribe", "topic": "run:abc"}``）
  * ``ClientUnsubscribe``（``{"action": "unsubscribe", "topic": "run:abc"}``）
  * ``ClientPing``（``{"action": "ping"}``）

服务端 → 客户端：
  * ``ServerAck``——确认 subscribe / unsubscribe 已被接受。
  * ``ServerError``——软错误（如主题非法、不是工作区成员）。
  * ``ServerEvent``——包裹转发给订阅者的 Redis pub/sub 载荷的信封。
  * ``ServerPong``——心跳 pong。

信封携带来源 ``topic``，因此单个连接可以在一条 socket 上多路复用
多个订阅，客户端无需自己维护频道路由表。

其他组件发出的事件类型（``ServerEvent.event``）：
  * ``run.queued`` / ``run.started`` / ``run.step.started`` / ``run.step.log`` /
``run.step.completed`` / ``run.completed``——runner（Task 13 / 15）。
  * ``mcp.provider.health``——MCP 健康监视器（packages/mcp/health.py）。
  * ``capability.changed``——工作区能力变更（Task 11）。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# 客户端 -> 服务端
# ---------------------------------------------------------------------------


class ClientSubscribe(BaseModel):
    """客户端请求订阅 ``topic``（如 ``run:cuid``）。"""

    model_config = ConfigDict(extra="forbid")

    action: Literal["subscribe"]
    topic: str = Field(min_length=1, max_length=256)


class ClientUnsubscribe(BaseModel):
    """客户端请求停止接收 ``topic`` 上的消息。"""

    model_config = ConfigDict(extra="forbid")

    action: Literal["unsubscribe"]
    topic: str = Field(min_length=1, max_length=256)


class ClientPing(BaseModel):
    """应用层 ping；服务端以 :class:`ServerPong` 回复。"""

    model_config = ConfigDict(extra="forbid")

    action: Literal["ping"]


ClientMessage = Annotated[
    ClientSubscribe | ClientUnsubscribe | ClientPing,
    Field(discriminator="action"),
]


# ---------------------------------------------------------------------------
# 服务端 -> 客户端
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    """``datetime.now(UTC)`` 工厂，使 Pydantic 输出带时区的 UTC 时间戳。"""
    return datetime.now(tz=UTC)


class ServerAck(BaseModel):
    """确认客户端的 subscribe/unsubscribe 已落地。"""

    model_config = ConfigDict(extra="forbid")

    type: Literal["ack"] = "ack"
    action: Literal["subscribe", "unsubscribe"]
    topic: str
    timestamp: datetime = Field(default_factory=_utcnow)


class ServerError(BaseModel):
    """软错误响应（**不会**关闭连接）。"""

    model_config = ConfigDict(extra="forbid")

    type: Literal["error"] = "error"
    code: str
    message: str
    timestamp: datetime = Field(default_factory=_utcnow)


class ServerPong(BaseModel):
    """对应用层 ping 的 pong 回复。"""

    model_config = ConfigDict(extra="forbid")

    type: Literal["pong"] = "pong"
    timestamp: datetime = Field(default_factory=_utcnow)


class ServerEvent(BaseModel):
    """把 Redis pub/sub 载荷转发给已订阅客户端的信封。

    ``payload`` 是不透明的 ``dict``——网关不解释事件专属
    schema；载荷形状由生产方（runner、mcp 健康监视器、capability 服务）
    负责。``event`` 与模块 docstring 中记录的规范类型列表一致。
    """

    model_config = ConfigDict(extra="forbid")

    type: Literal["event"] = "event"
    topic: str
    event: str
    payload: dict[str, object] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=_utcnow)


class ServerHeartbeat(BaseModel):
    """服务端发起的 30 秒心跳（让客户端察觉半开 socket）。"""

    model_config = ConfigDict(extra="forbid")

    type: Literal["heartbeat"] = "heartbeat"
    timestamp: datetime = Field(default_factory=_utcnow)
