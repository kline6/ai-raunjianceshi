"""代理对话端点（M3-12 / M3-13）。

``POST /agent/chat`` 以 SSE token 帧流式返回助手回复，并把
工具调用请求同步到 WS 网关上。未配置通过校验的
有效 ``LLMConfig`` 的工作区，在流开启之前就以 ``409`` 拒绝。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from arq.connections import ArqRedis
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.llm_config import LLMConfig
from divine_db.repositories.agent_sessions import AgentSessionRepo
from divine_db.repositories.llm_configs import LLMConfigRepo
from divine_shared.domain.enums import MessageRole
from divine_shared.schemas.agent_chat import ChatRequest, ChatSseEvent

from divine_api.auth.db import get_async_session
from divine_api.deps.arq import get_arq
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.deps.tier import require_llm_ready
from divine_api.services.agent_chat_service import AgentChatService
from divine_api.services.llm_credentials import resolve_for_config
from divine_api.services.model_catalog import MODEL_CATALOG

router = APIRouter(prefix="/api/v1", tags=["agent"])


def _format_sse(event: ChatSseEvent) -> str:
    return f"event: {event.kind}\ndata: {json.dumps(event.data)}\n\n"


def _model_for(payload: ChatRequest, config: LLMConfig) -> str:
    """本轮请求使用的模型：面板的选定项，或工作区默认模型。

    该选定项要对照服务商的模型目录校验，而不是直接透传，
    以免请求在工作区凭证上指名任意模型。当前已配置的模型始终放行——
    工作区完全可能配置了策展表尚未收录的模型。
    """
    wanted = (payload.model or "").strip()
    if not wanted or wanted == config.model:
        return config.model
    catalog = MODEL_CATALOG.get(config.provider.strip().lower(), [])
    if wanted not in {str(entry["id"]) for entry in catalog}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"model {wanted!r} is not one this provider offers",
        )
    return wanted


@router.post("/agent/chat", dependencies=[Depends(require_llm_ready)])
async def agent_chat(
    payload: ChatRequest,
    request: Request,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis | None = Depends(get_arq),
) -> StreamingResponse:
    """以流式返回对话模式的回复（SSE token + WS 工具事件）。"""
    config = await LLMConfigRepo(session).get_active(ctx.workspace_id)
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="no active LLM configured for this workspace",
        )

    model = _model_for(payload, config)
    credential = await resolve_for_config(session, config)
    ws_redis = getattr(request.app.state, "ws_redis", None)

    async def publish(envelope: dict[str, object]) -> None:
        if ws_redis is not None:
            await ws_redis.publish(f"workspace:{ctx.workspace_id}", json.dumps(envelope))

    svc = AgentChatService(session, ctx=ctx, arq=arq)

    async def stream() -> AsyncIterator[bytes]:
        async for event in svc.stream(
            payload,
            credential=credential,
            model=model,
            publish=publish,
        ):
            yield _format_sse(event).encode()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/agent/chat/{session_id}/history")
async def agent_chat_history(
    session_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> list[dict[str, str]]:
    """回放已存储的对话，使面板在页面刷新后仍能恢复。

    USER 轮次映射为 ``user``，AGENT 轮次映射为 ``assistant``。会话不存在
    或属于其他工作区时返回 404（不泄漏作用域信息）。
    """
    repo = AgentSessionRepo(session)
    agent_session = await repo.get_by_id(session_id)
    if agent_session is None or agent_session.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    messages = await repo.list_messages(session_id)
    return [
        {
            "role": "assistant" if m.role == MessageRole.AGENT else "user",
            "content": m.content,
        }
        for m in messages
        if m.role in (MessageRole.USER, MessageRole.AGENT)
    ]
