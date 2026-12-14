"""供生命周期 / MCP 客户端使用的 LLM 补全代理（docs/API.md §4）。

``POST /api/v1/llm/complete`` 针对工作区**当前生效**的 LLM 配置执行一次
一次性补全。认证接受 API 密钥（``sk_divine_…``）或会话——
``divine test`` 生命周期使用它的发布 API 密钥，因此服务商密钥
**绝不**离开服务端（CLAUDE.md：所有 AI 调用都走
``packages/agent``；LLM 服务商按工作区配置、AES 加密）。

当前生效的 LLM 尚未通过校验的工作区，本端点会拒绝。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from divine_agent.providers.base import ChatMessage, ModelCall, ProviderError
from divine_db.repositories.llm_configs import LLMConfigRepo
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.deps.api_key import tenant_via_api_key_or_session
from divine_api.deps.scope import TenantContext
from divine_api.services.llm_credentials import provider_for_config

router = APIRouter(prefix="/api/v1", tags=["llm"])

_LLM_WRITER_ROLES: frozenset[Role] = frozenset({Role.QA, Role.ADMIN, Role.OWNER})


def _require_llm_writer(
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
) -> TenantContext:
    if ctx.role not in _LLM_WRITER_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission denied: QA role or higher is required to access workspace LLM completions.",
        )
    return ctx


class LlmCompleteRequest(BaseModel):
    """一次性补全请求。刻意做得很小——这里只是生命周期代码生成 / 富化的
    代理，不是聊天接口（聊天是 /agent/chat）。
    """

    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    prompt: str = Field(min_length=1, max_length=200_000)
    system: str | None = Field(default=None, max_length=50_000)
    max_tokens: int = Field(default=4096, ge=1, le=32_000, alias="maxTokens")
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)


class LlmCompleteResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    content: str
    model: str
    tokens_in: int = Field(serialization_alias="tokensIn")
    tokens_out: int = Field(serialization_alias="tokensOut")
    cost_usd: float = Field(serialization_alias="costUsd")


@router.post("/llm/complete", response_model=LlmCompleteResponse)
async def llm_complete(
    body: LlmCompleteRequest,
    ctx: TenantContext = Depends(_require_llm_writer),
    session: AsyncSession = Depends(get_async_session),
) -> LlmCompleteResponse:
    """经工作区当前生效的 LLM 服务商代理一次补全。"""
    config = await LLMConfigRepo(session).get_active(ctx.workspace_id)
    if config is None or config.last_validated_at is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="a validated active LLM is required for this workspace",
        )
    provider = await provider_for_config(session, config)
    messages: list[ChatMessage] = []
    if body.system:
        messages.append(ChatMessage(role="system", content=body.system))
    messages.append(ChatMessage(role="user", content=body.prompt))
    call = ModelCall(
        model=config.model,
        messages=messages,
        max_tokens=body.max_tokens,
        temperature=body.temperature,
    )
    try:
        result = await provider.complete(call)
    except ProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"LLM provider error: {exc}",
        ) from exc
    return LlmCompleteResponse(
        content=result.content,
        model=result.model,
        tokens_in=result.tokens_in,
        tokens_out=result.tokens_out,
        cost_usd=result.cost_usd,
    )
