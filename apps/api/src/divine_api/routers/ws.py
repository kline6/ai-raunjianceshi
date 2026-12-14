"""``GET /ws?token=<jwt>``——带认证的 WebSocket 网关。

Cookie 在跨源 WebSocket 升级过程中无法可靠存活（各浏览器
``SameSite`` 语义不同，且没有预检），因此客户端把与 HTTP 相同的
FastAPI-Users JWT 作为查询参数传入。我们用与 HTTP 认证
（``divine_api.auth.manager``）相同的 :class:`JWTStrategy` 校验它，
保证只有一条认证代码路径。

令牌无效/缺失时，我们以自定义码 ``4401`` 关闭（RFC 6455 把
``4000-4999`` 预留给应用自定义码；``4401`` 对应 HTTP 401）。
默认的 ``1008 Policy Violation`` 会与限流 / 主题拒绝难以区分。

处理器维持一个紧凑的循环：

  1. accept，
  2. 注册到 ``app.state.ws_manager``，
  3. 启动 30s 心跳任务，
  4. 读取 JSON 帧 → 分发 ``subscribe`` / ``unsubscribe`` / ``ping``，
  5. 断连时：取消心跳 + 清理管理器状态。

清理放在 ``finally`` 中执行，因此循环内崩溃也会释放
该连接占用的频道。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import structlog
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from divine_api.auth.db import async_session_maker, get_async_session
from divine_api.auth.manager import get_jwt_strategy
from divine_api.ws.manager import WsConnection, WsConnectionManager
from divine_api.ws.messages import (
    ClientMessage,
    ClientPing,
    ClientSubscribe,
    ClientUnsubscribe,
    ServerAck,
    ServerError,
    ServerHeartbeat,
    ServerPong,
)

if TYPE_CHECKING:
    from divine_db.models.user import User

log = structlog.get_logger(__name__)

router = APIRouter(tags=["ws"])

WS_CLOSE_AUTH = 4401
"""Custom WS close code for auth failure. RFC 6455 reserves 4000-4999 for apps."""

HEARTBEAT_INTERVAL_SECONDS = 30.0


@asynccontextmanager
async def _resolve_session(websocket: WebSocket) -> AsyncIterator[AsyncSession]:
    """产出 :class:`AsyncSession`，并遵循测试期的依赖注入覆盖。

    WS 处理器运行在 FastAPI Depends 图**之外**（在 ``websocket.accept()``
    之前无法 ``Depends``），因此对任何经 :data:`async_session_maker`
    直接打开的会话，标准的 ``app.dependency_overrides[get_async_session]``
    模式会被绕过。我们在此手工遵循该覆盖——测试注入绑定到
    pgvector testcontainer 的会话，WS 认证路径会像 HTTP 路由
    一样取到它。
    """
    override = websocket.app.dependency_overrides.get(get_async_session)
    if override is not None:
        gen = override()
        # FastAPI 依赖覆盖可能是异步生成器，也可能是返回会话的普通
        # 可调用对象；目前只用到异步生成器这一种形态
        # （见 :func:`get_async_session`），因此我们直接驱动它。
        session = await gen.__anext__()
        try:
            yield session
        finally:
            with contextlib.suppress(StopAsyncIteration):
                await gen.__anext__()
        return
    async with async_session_maker() as session:
        yield session


async def _resolve_user_from_token(websocket: WebSocket, token: str | None) -> User | None:
    """经 FastAPI-Users 的 JWT 策略解码 ``token`` 并加载 User 行。

    与 :class:`fastapi_users.authentication.JWTStrategy.read_token` 对 HTTP
    请求所做的完全一致，但不走完整的 FastAPI DI 图（在 WS 处理器中
    ``accept()`` 之前我们用不了它）。成功返回 :class:`User`，任何失败
    （JWT 有误、用户不存在、数据库错误）返回 ``None``。

    同源升级（由本部署提供的 SPA）会带 ``divine_session``
    cookie，因此缺少 ``?token=`` 时回退到 cookie 里的 JWT——由同一策略
    校验两者。无法发送 cookie 的跨源客户端继续使用显式的
    查询令牌。
    """
    if not token:
        token = websocket.cookies.get("divine_session")
    if not token:
        return None

    # 延迟 import，把冷启动开销从 ws.py 的导入里挪出去。
    from fastapi_users.exceptions import InvalidID, UserNotExists
    from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
    from divine_db.models.user import OAuthAccount
    from divine_db.models.user import User as UserModel

    from divine_api.auth.manager import UserManager

    strategy = get_jwt_strategy()

    async with _resolve_session(websocket) as session:
        user_db: SQLAlchemyUserDatabase[UserModel, uuid.UUID] = SQLAlchemyUserDatabase(
            session, UserModel, OAuthAccount
        )
        manager = UserManager(user_db)
        try:
            user = await strategy.read_token(token, manager)
        except (InvalidID, UserNotExists):
            return None
        except Exception:  # pragma: no cover——防御性分支，JWTStrategy 不会抛出
            log.warning("ws.auth.token_read_failed")
            return None
        if user is None:
            return None
        if not user.is_active:
            return None
        return user


async def _user_workspace_ids(websocket: WebSocket, user_id: uuid.UUID) -> set[str]:
    """返回该用户所属的工作区 id 集合。

    用于门禁 ``workspace:<id>`` 订阅，使持有令牌者无法监听
    自己不属于的工作区。
    """
    from divine_db.models.tenancy import Membership

    async with _resolve_session(websocket) as session:
        rows = await session.execute(
            select(Membership.workspace_id).where(Membership.user_id == user_id)
        )
        return {row[0] for row in rows.all()}


async def _recorder_session_in_workspace(
    websocket: WebSocket, session_id: str, workspace_ids: set[str]
) -> bool:
    """返回 ``recorder:<id>`` 是否属于该用户所在的工作区。

    录制房间（``recorder:<session_id>``）并非以工作区命名，
    因此与 ``workspace:<id>`` 不同，无法仅凭主题授权——我们
    解析会话的 ``workspace_id`` 再校验成员身份。未知 id
    （或属于其他租户的 id）同样被拒绝（不泄露存在性）。
    """
    from divine_db.models.recorder_session import RecorderSession

    async with _resolve_session(websocket) as session:
        ws_id = await session.scalar(
            select(RecorderSession.workspace_id).where(RecorderSession.id == session_id)
        )
    return ws_id is not None and ws_id in workspace_ids


def _is_allowed_topic(topic: str, workspace_ids: set[str]) -> tuple[bool, str | None]:
    """按用户被允许的命名空间校验主题。

    返回 ``(allowed, error_code)``——错误码与网关接好后
    ``docs/API.md`` 中记载的短字面量一致（``unknown_topic``、
    ``workspace_forbidden``）。``recorder:<id>`` 主题由 subscribe 处理器
    单独校验（异步、按会话归属）。
    """
    if topic.startswith("workspace:"):
        ws_id = topic.split(":", 1)[1]
        if ws_id and ws_id in workspace_ids:
            return True, None
        return False, "workspace_forbidden"
    if topic.startswith(("run:", "mcp.provider.health", "capability.changed")):
        # runner 扇出的执行级事件；mcp/capability 是全局
        # 事件流，在上游按工作区限定（由发布方选择
        # 频道）。已认证用户可以看到它们。
        return True, None
    return False, "unknown_topic"


async def _heartbeat(websocket: WebSocket) -> None:
    """每 30s 发送一帧 ``{"type": "heartbeat"}``，直到被取消。"""
    try:
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
            try:
                await websocket.send_text(ServerHeartbeat().model_dump_json())
            except Exception:
                return
    except asyncio.CancelledError:
        return


def _parse_client_message(raw: str) -> ClientMessage | None:
    """解析并校验一个入站 JSON 帧；遇到垃圾数据返回 ``None``。"""
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(decoded, dict):
        return None
    try:
        action = decoded.get("action")
        if action == "subscribe":
            return ClientSubscribe.model_validate(decoded)
        if action == "unsubscribe":
            return ClientUnsubscribe.model_validate(decoded)
        if action == "ping":
            return ClientPing.model_validate(decoded)
    except ValidationError:
        return None
    return None


@router.websocket("/ws")
async def ws_endpoint(websocket: WebSocket, token: str | None = Query(default=None)) -> None:
    """经 JWT 认证的 WebSocket 入口。"""
    user = await _resolve_user_from_token(websocket, token)
    if user is None:
        await websocket.close(code=WS_CLOSE_AUTH, reason="auth")
        return

    manager_obj = getattr(websocket.app.state, "ws_manager", None)
    if not isinstance(manager_obj, WsConnectionManager):
        # lifespan 未能接好管理器；此处直接拒绝，而不是在订阅时崩溃。
        await websocket.close(code=WS_CLOSE_AUTH, reason="unavailable")
        return
    manager: WsConnectionManager = manager_obj

    await websocket.accept()

    workspace_ids = await _user_workspace_ids(websocket, user.id)
    conn = WsConnection(ws=websocket, user_id=str(user.id))
    await manager.add(conn)
    heartbeat_task = asyncio.create_task(_heartbeat(websocket), name="ws-heartbeat")

    try:
        while True:
            raw = await websocket.receive_text()
            msg = _parse_client_message(raw)
            if msg is None:
                await websocket.send_text(
                    ServerError(code="invalid_message", message="malformed frame").model_dump_json()
                )
                continue

            if isinstance(msg, ClientPing):
                await websocket.send_text(ServerPong().model_dump_json())
                continue

            if msg.topic.startswith("recorder:"):
                # 录制房间按会话归属授权（异步查询），
                # 而不是按主题形状——只把 ``recorder:<id>`` 实时事件转发给
                # 该会话所在工作区的成员。
                session_id = msg.topic.split(":", 1)[1]
                allowed = bool(session_id) and await _recorder_session_in_workspace(
                    websocket, session_id, workspace_ids
                )
                err = None if allowed else "workspace_forbidden"
            else:
                allowed, err = _is_allowed_topic(msg.topic, workspace_ids)
            if not allowed:
                await websocket.send_text(
                    ServerError(
                        code=err or "forbidden",
                        message=f"topic '{msg.topic}' rejected",
                    ).model_dump_json()
                )
                continue

            if isinstance(msg, ClientSubscribe):
                await manager.subscribe(conn, msg.topic)
                await websocket.send_text(
                    ServerAck(action="subscribe", topic=msg.topic).model_dump_json()
                )
            elif isinstance(msg, ClientUnsubscribe):
                await manager.unsubscribe(conn, msg.topic)
                await websocket.send_text(
                    ServerAck(action="unsubscribe", topic=msg.topic).model_dump_json()
                )
    except WebSocketDisconnect:
        pass
    finally:
        heartbeat_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await heartbeat_task
        await manager.remove(conn)
