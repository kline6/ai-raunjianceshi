"""工作区 LLM 配置与校验服务。

负责工作区 BYO-LLM 生命周期：校验服务商/密钥、持久化生效的
``LLMConfig``（密钥经 AES-GCM 加密）、经服务商层测试连接，
并在 LLM 就绪状态变化时重算物化的 ``WorkspaceCapability`` 行。

从不直接 import LiteLLM：连接测试走已存储的工作区
配置与 ``divine_agent.providers``。
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from divine_agent.providers.base import ChatMessage, ModelCall, ProviderError
from divine_core.capabilities import (
    AutonomyLevel as CoreAutonomy,
)
from divine_core.capabilities import (
    compute_autonomy,
    compute_features,
    resolve_embeddings,
)
from divine_core.code_assist import (
    CODE_ASSIST_VARIANTS,
)
from divine_core.llm_credentials import (
    CHATGPT_PROVIDER,
    GOOGLE_VERTEX_PROVIDER,
    CredentialError,
)
from divine_core.oauth import StoredOAuthTokens
from divine_db.audit import write_audit
from divine_db.models.llm_config import AUTH_METHOD_API_KEY, AUTH_METHOD_OAUTH
from divine_db.repositories.llm_configs import LLMConfigCreate, LLMConfigRepo, LLMConfigUpdate
from divine_db.repositories.workspace_capabilities import WorkspaceCapabilityRepo
from divine_shared.domain.enums import AutonomyLevel

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_db.models.llm_config import LLMConfig

    from divine_api.deps.scope import TenantContext

_BASE_URL_REQUIRED_PROVIDERS = frozenset({"ollama", "llamacpp", "vllm", "lmstudio"})
_SUPPORTED_PROVIDERS = frozenset(
    {
        "anthropic",
        "openai",
        "gemini",
        "groq",
        "openrouter",
        "azure",
        "bedrock",
        "vertex",
        "deepseek",
        "mock",
        CHATGPT_PROVIDER,
        GOOGLE_VERTEX_PROVIDER,
        *CODE_ASSIST_VARIANTS,
    }
)
# 无需粘贴 API 密钥即可认证的服务商（IAM、OAuth 或 mock）。
_KEYLESS = frozenset(
    {"bedrock", "vertex", "mock", CHATGPT_PROVIDER, GOOGLE_VERTEX_PROVIDER, *CODE_ASSIST_VARIANTS}
)
# ``custom`` = 任何托管式 OpenAI 兼容端点（网关/路由器/代理），由
# 用户通过 base URL 指定。其 API 密钥可选（取决于网关）；
# base URL 必填——没有默认端点可回退。
_CUSTOM = "custom"


class LLMConfigError(Exception):
    """写 LLM 配置时的校验失败。``code`` 是 API 错误码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def known_providers() -> frozenset[str]:
    return _BASE_URL_REQUIRED_PROVIDERS | _SUPPORTED_PROVIDERS | {_CUSTOM}


def api_key_hint(plaintext: str | None) -> str | None:
    """渲染脱敏的密钥提示（``sk-a…last4``）。未存密钥时返回 ``None``。"""
    if not plaintext:
        return None
    if len(plaintext) <= 8:
        return "…" + plaintext[-2:]
    return f"{plaintext[:4]}…{plaintext[-4:]}"


class LLMConfigService:
    def __init__(self, session: AsyncSession, ctx: TenantContext) -> None:
        self._session = session
        self._ctx = ctx
        self._llm = LLMConfigRepo(session)
        self._caps = WorkspaceCapabilityRepo(session)

    async def get_active(self) -> LLMConfig | None:
        return await self._llm.get_active(self._ctx.workspace_id)

    def _validate(
        self,
        provider: str,
        model: str,
        api_key: str | None,
        base_url: str | None,
        *,
        auth_method: str = AUTH_METHOD_API_KEY,
        oauth_tokens: StoredOAuthTokens | None = None,
        config: dict[str, object] | None = None,
    ) -> None:
        p = provider.strip().lower()
        if p not in known_providers():
            raise LLMConfigError("UNKNOWN_PROVIDER", f"unsupported provider {provider!r}")
        if not model.strip():
            raise LLMConfigError("INVALID_MODEL", "model is required")
        # ``chatgpt`` 携带的是一组令牌、从不携带密钥——除此之外没有
        # 可用于认证的东西，所以没有令牌的配置永远跑不起来。
        if p == CHATGPT_PROVIDER and (auth_method != AUTH_METHOD_OAUTH or oauth_tokens is None):
            raise LLMConfigError(
                "MISSING_OAUTH_TOKENS",
                f"provider {CHATGPT_PROVIDER} requires signing in with ChatGPT",
            )
        # 以登录用户身份访问 Vertex 需要两半：用于
        # 认证的令牌，以及指明其所认证项目与区域的
        # 端点。任一都无法从另一个推回。
        if p == GOOGLE_VERTEX_PROVIDER:
            if auth_method != AUTH_METHOD_OAUTH or oauth_tokens is None:
                raise LLMConfigError(
                    "MISSING_OAUTH_TOKENS",
                    f"provider {GOOGLE_VERTEX_PROVIDER} requires signing in with Google",
                )
            if not base_url:
                raise LLMConfigError(
                    "MISSING_BASE_URL",
                    f"provider {GOOGLE_VERTEX_PROVIDER} requires config.base_url",
                )
        # Code Assist 配置携带其登录过程发现的项目；
        # 没有它无法构造请求信封。
        if p in CODE_ASSIST_VARIANTS:
            if auth_method != AUTH_METHOD_OAUTH or oauth_tokens is None:
                raise LLMConfigError(
                    "MISSING_OAUTH_TOKENS", f"provider {p} requires signing in with Google"
                )
            if not (config or {}).get("project"):
                raise LLMConfigError("MISSING_PROJECT", f"provider {p} requires config.project")
        if p in _BASE_URL_REQUIRED_PROVIDERS and not base_url:
            raise LLMConfigError("MISSING_BASE_URL", f"provider {p} requires config.base_url")
        if p == _CUSTOM and not base_url:
            raise LLMConfigError("MISSING_BASE_URL", "custom provider requires config.base_url")
        if p in _SUPPORTED_PROVIDERS and p not in _KEYLESS and not api_key:
            raise LLMConfigError("MISSING_API_KEY", f"provider {p} requires an api key")

    async def set_config(
        self,
        *,
        provider: str,
        model: str,
        api_key: str | None,
        config: dict[str, object],
        auth_method: str = AUTH_METHOD_API_KEY,
        oauth_tokens: StoredOAuthTokens | None = None,
        audit_action: str = "llm_config.set",
    ) -> LLMConfig:
        """创建/轮换生效配置，然后重算能力（M3-3）。

                ``auth_method`` / ``oauth_tokens`` 携带 Sign in with ChatGPT 会话
                （见 :mod:`divine_api.services.chatgpt_oauth_service`）；保持默认值
                时写入行为与粘贴密钥轮换完全一致。
        """
        config = config or {}
        existing = await self.get_active()

        # 若未提供新密钥/令牌则保留既有服务商凭证：
        effective_api_key = api_key
        if (
            effective_api_key is None
            and existing is not None
            and existing.provider == provider
            and existing.auth_method == AUTH_METHOD_API_KEY
            and existing.api_key_encrypted is not None
        ):
            effective_api_key = existing.api_key_encrypted

        effective_tokens = oauth_tokens
        if (
            effective_tokens is None
            and existing is not None
            and existing.provider == provider
            and existing.auth_method == AUTH_METHOD_OAUTH
            and existing.oauth_tokens is not None
        ):
            effective_tokens = existing.oauth_tokens

        base_url = config.get("base_url") if isinstance(config.get("base_url"), str) else None
        self._validate(
            provider,
            model,
            effective_api_key,
            base_url if isinstance(base_url, str) else None,
            auth_method=auth_method,
            oauth_tokens=effective_tokens,
            config=config,
        )

        tokens_json = (
            oauth_tokens.model_dump_json()
            if oauth_tokens is not None
            else (
                existing.oauth_tokens_encrypted
                if (
                    existing is not None
                    and existing.provider == provider
                    and auth_method == AUTH_METHOD_OAUTH
                )
                else None
            )
        )
        target_api_key = (
            api_key
            if api_key is not None
            else (
                existing.api_key_encrypted
                if (
                    existing is not None
                    and existing.provider == provider
                    and auth_method == AUTH_METHOD_API_KEY
                )
                else None
            )
        )

        # 检测生效配置是否真的发生了变化
        key_changed = (
            target_api_key != existing.api_key_encrypted
            if (existing is not None and auth_method == AUTH_METHOD_API_KEY)
            else False
        )
        tokens_changed = (
            tokens_json != existing.oauth_tokens_encrypted
            if (existing is not None and auth_method == AUTH_METHOD_OAUTH)
            else False
        )
        config_changed = (
            existing is None
            or existing.provider != provider
            or existing.model != model
            or (existing.config_json or {}) != config
            or existing.auth_method != auth_method
            or key_changed
            or tokens_changed
        )

        if existing is not None:
            await self._llm.update(
                existing.id,
                LLMConfigUpdate(
                    provider=provider,
                    model=model,
                    api_key_encrypted=target_api_key,
                    config_json=config,
                    is_active=True,
                    auth_method=auth_method,
                    oauth_tokens_encrypted=tokens_json,
                ),
            )
            row = existing
            row.api_key_encrypted = target_api_key
            row.oauth_tokens_encrypted = tokens_json
            if config_changed:
                row.last_validated_at = None
            else:
                row.last_validated_at = existing.last_validated_at
        else:
            row = await self._llm.create(
                LLMConfigCreate(
                    workspace_id=self._ctx.workspace_id,
                    provider=provider,
                    model=model,
                    api_key_encrypted=target_api_key,
                    config_json=config,
                    is_active=True,
                    auth_method=auth_method,
                    oauth_tokens_encrypted=tokens_json,
                )
            )
        llm_ready = row.last_validated_at is not None
        await self._refresh_capability(llm_ready=llm_ready)
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action=audit_action,
            resource_type="llm_config",
            resource_id=row.id,
            metadata={"provider": provider, "model": model, "auth_method": auth_method},
        )
        await self._session.commit()
        await self._session.refresh(row)
        return row

    async def clear_config(self) -> bool:
        """停用生效配置。返回此前是否存在生效配置。"""
        existing = await self.get_active()
        if existing is None:
            return False
        await self._llm.update(existing.id, LLMConfigUpdate(is_active=False))
        await self._refresh_capability(llm_ready=False)
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="llm_config.clear",
            resource_type="llm_config",
            resource_id=existing.id,
            metadata={"provider": existing.provider},
        )
        await self._session.commit()
        return True

    async def _refresh_capability(self, *, llm_ready: bool) -> None:
        """LLM 状态变更后重算功能与自主度状态。

                覆盖布尔功能开关的同时保留 ``features_json`` 中的非开关条目
                （尤其是 M2-9 的 ``routing_overrides``）。LLM 不可用
                会将自主度强制回 MANUAL。
        """
        embeddings = resolve_embeddings()
        flags = compute_features(llm_ready, embeddings)
        current = await self._caps.get(self._ctx.workspace_id)
        merged: dict[str, object] = dict(current.features_json) if current else {}
        merged.update(flags)

        if not llm_ready:
            autonomy = AutonomyLevel.MANUAL
        elif current is not None and current.autonomy_level is not AutonomyLevel.MANUAL:
            autonomy = current.autonomy_level
        else:
            default = compute_autonomy(True).default
            autonomy = AutonomyLevel(CoreAutonomy(default).value)

        await self._caps.upsert(
            self._ctx.workspace_id,
            autonomy=autonomy,
            features=merged,
        )

    async def test_connection(self) -> tuple[bool, int, str, str | None, str | None]:
        """用一次 1 token 的补全校验已保存的生效配置。"""
        active = await self.get_active()
        if active is None:
            return (
                False,
                0,
                "",
                "CONFIG_NOT_SAVED",
                "Save the LLM configuration before testing it.",
            )

        from divine_api.services.llm_credentials import provider_for_config

        start = time.perf_counter()
        try:
            impl = await provider_for_config(self._session, active)
        except CredentialError as exc:
            latency = int((time.perf_counter() - start) * 1000)
            return (False, latency, "", exc.code, exc.message)
        call = ModelCall(
            model=active.model,
            messages=[ChatMessage(role="user", content="ping")],
            max_tokens=1,
            temperature=0.0,
        )
        try:
            result = await impl.complete(call)
        except ProviderError as exc:
            latency = int((time.perf_counter() - start) * 1000)
            msg = exc.message
            code = exc.code
            lower_msg = msg.lower()
            if "auth" in lower_msg or "unauthorized" in lower_msg or "api key" in lower_msg:
                code = "PROVIDER_AUTH"
            elif any(
                k in lower_msg
                for k in (
                    "connection reset",
                    "connection refused",
                    "connect call failed",
                    "broken pipe",
                    "peer",
                )
            ):
                code = "UPSTREAM_DISCONNECTED"
                msg = f"{msg} — Upstream host/proxy closed or reset connection. Check network, VPN, or local proxy."
            elif any(k in lower_msg for k in ("timeout", "timed out", "deadline")):
                code = "UPSTREAM_TIMEOUT"
                msg = (
                    f"{msg} — Provider connection timed out. Upstream may be slow or unresponsive."
                )
            return (False, latency, "", code, msg)
        except Exception as exc:
            latency = int((time.perf_counter() - start) * 1000)
            msg = str(exc)
            lower_msg = msg.lower()
            code = "CONNECTION_ERROR"
            if any(
                k in lower_msg
                for k in (
                    "connection reset",
                    "connection refused",
                    "connect call failed",
                    "broken pipe",
                    "peer",
                )
            ):
                code = "UPSTREAM_DISCONNECTED"
                msg = f"{msg} — Upstream host/proxy closed or reset connection. Check network, VPN, or local proxy."
            elif any(k in lower_msg for k in ("timeout", "timed out", "deadline")):
                code = "UPSTREAM_TIMEOUT"
                msg = (
                    f"{msg} — Provider connection timed out. Upstream may be slow or unresponsive."
                )
            return (False, latency, "", code, msg)
        latency = int((time.perf_counter() - start) * 1000)
        await self._llm.update(active.id, LLMConfigUpdate(last_validated_at=datetime.now(tz=UTC)))
        await self._refresh_capability(llm_ready=True)
        await self._session.commit()
        return (True, latency, result.model, None, None)
