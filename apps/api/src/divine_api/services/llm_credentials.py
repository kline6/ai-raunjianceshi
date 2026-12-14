"""把工作区活跃的 ``LLMConfig`` 变成一个可用的 LLM 服务商。

对 :mod:`divine_core.llm_credentials` 的薄封装：那个模块决定存储的凭证
意味着什么，本模块提供 HTTP 客户端、持久化刷新后的
令牌集，并返回一个服务商。调用点绝不应自己读
``api_key_encrypted`` 或从 ``config_json`` 里挖 ``base_url``——
「使用 ChatGPT 登录」的配置两者都没有。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
from divine_agent.providers.litellm_router import get_provider
from divine_core.code_assist import ANTIGRAVITY_PROVIDER, CODE_ASSIST_VARIANTS
from divine_core.llm_credentials import (
    CHATGPT_PROVIDER,
    GOOGLE_VERTEX_PROVIDER,
    ResolvedCredential,
    resolve_credential,
)
from divine_db.repositories.llm_configs import LLMConfigRepo, LLMConfigUpdate

from divine_api.settings import get_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_agent.providers.base import LLMProvider
    from divine_db.models.llm_config import LLMConfig

_REFRESH_TIMEOUT = 30.0


def _client_credentials(provider: str) -> tuple[str | None, str | None]:
    """本部署用来为 ``provider`` 刷新令牌的 OAuth 客户端。

        每个服务商都有自己的注册；把某个服务商的 client id 交给
        另一个的令牌端点会让刷新失败，而这种失败会在很久之后表现为
        过期凭证，而不是配置错误。
    """
    settings = get_settings()
    if provider.strip().lower() == CHATGPT_PROVIDER:
        return settings.chatgpt_oauth_client_id, None
    key = provider.strip().lower()
    if key == GOOGLE_VERTEX_PROVIDER:
        return (
            settings.llm_google_oauth_client_id or None,
            settings.llm_google_oauth_client_secret or None,
        )
    spec = CODE_ASSIST_VARIANTS.get(key)
    if spec is not None:
        if key == ANTIGRAVITY_PROVIDER:
            # 与登录时相同的优先级（GoogleOAuthService.__init__）：
            # 用与签发令牌不同的客户端去刷新会失败，
            # 读起来像是会话自己过期了。
            return (
                settings.llm_antigravity_oauth_client_id or spec.client_id or None,
                settings.llm_antigravity_oauth_client_secret or spec.client_secret or None,
            )
        return spec.client_id or None, spec.client_secret or None
    return None, None


async def resolve_for_config(session: AsyncSession, config: LLMConfig) -> ResolvedCredential:
    """把 ``config`` 解析为调用参数，到期则刷新其令牌。

        刷新后的令牌集会在返回前写回，使下一个调用方
        不必重复这次往返。
    """
    client_id, client_secret = _client_credentials(config.provider)
    async with httpx.AsyncClient(timeout=_REFRESH_TIMEOUT) as client:
        credential, persist = await resolve_credential(
            client,
            provider=config.provider,
            api_key=config.api_key_encrypted,
            base_url=config.base_url,
            oauth_tokens_json=config.oauth_tokens_encrypted,
            config=dict(config.config_json or {}),
            client_id=client_id,
            client_secret=client_secret,
        )
    if persist is not None:
        await LLMConfigRepo(session).update(
            config.id, LLMConfigUpdate(oauth_tokens_encrypted=persist)
        )
        await session.commit()
    return credential


async def provider_for_config(session: AsyncSession, config: LLMConfig) -> LLMProvider:
    """解析 ``config`` 并为它构建服务商。"""
    credential = await resolve_for_config(session, config)
    return provider_for_credential(credential)


def provider_for_credential(credential: ResolvedCredential) -> LLMProvider:
    """从已解析的凭证构建服务商。

        供在路由层解析并把各部件向下传递的调用路径使用。
    """
    return get_provider(
        credential.provider,
        api_key=credential.api_key,
        base_url=credential.base_url,
        extra_headers=credential.extra_headers or None,
        extra_body=credential.extra_body or None,
    )
