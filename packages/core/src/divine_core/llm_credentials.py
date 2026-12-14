"""把存储的 LLM 配置解析成 LLM 调用所需的参数。

工作区凭证不再只是一个密钥：OAuth 配置携带会过期的 token
集合，而要调用它背后的后端需要 base URL —— 有时还需要
一个 header —— 这些密钥路径一无所知。每个调用方过去都自己
读 ``api_key_encrypted`` 并从 ``config_json`` 里挖 ``base_url``，
在只有一种凭证形状时没问题，一旦有两种
就错了。

本模块就是那个唯一的地方。它保持纯粹 —— 纯值进、纯值出，
不碰数据库 —— 因此 API 和执行器都能用它，而不必互相
导入。刷新需要网络，所以调用方传入 HTTP 客户端，并在
有 token 块返回时把它持久化。

每个 OAuth 认证的服务商向 :data:`OAUTH_BACKENDS` 贡献一条
:class:`OAuthBackend` 条目。分派按服务商键进行，而不是按「这一行
是否带 token」，否则第二个 OAuth 服务商会拿到
第一个的 base URL 和 header。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Protocol

from pydantic import BaseModel, ConfigDict

from divine_core.chatgpt_oauth import DEFAULT_CLIENT_ID
from divine_core.chatgpt_oauth import refresh_tokens as _refresh_chatgpt
from divine_core.code_assist import CODE_ASSIST_VARIANTS
from divine_core.google_oauth import DEFAULT_CLIENT_ID as _GOOGLE_CLIENT_ID
from divine_core.google_oauth import refresh_tokens as _refresh_google
from divine_core.oauth import OAuthTokens, StoredOAuthTokens, needs_refresh

if TYPE_CHECKING:
    import httpx

#: 通过 Sign in with ChatGPT 认证的配置的服务商键。
CHATGPT_PROVIDER: Final = "chatgpt"
# Codex 对话的 ChatGPT-plan 端点。与 api.openai.com 不同，它不是
# 有文档的 API 面；它是订阅凭证被接受的地方。
CHATGPT_API_BASE: Final = "https://chatgpt.com/backend-api/codex"
_ACCOUNT_HEADER: Final = "chatgpt-account-id"

#: 以已登录 Google 用户身份到达 Vertex AI 的服务商键。
GOOGLE_VERTEX_PROVIDER: Final = "google-vertex"


class RefreshFn(Protocol):
    """在某个认证服务上用 refresh token 换一份新 token 集合。"""

    async def __call__(
        self,
        client: httpx.AsyncClient,
        *,
        client_id: str,
        client_secret: str | None = None,
        refresh_token: str,
    ) -> OAuthTokens:
        """返回刷新后的 token；失败时抛后端自己的错误类型。"""
        ...


@dataclass(frozen=True)
class OAuthBackend:
    """一个 OAuth 认证的服务商与下一个之间的差异。

    ``api_base`` 只是默认值：自带 ``base_url`` 的配置
    会保留它，端点依赖账号的服务商（比如 GCP 项目）
    正是这样按工作区提供 URL。
    """

    api_base: str | None
    refresh: RefreshFn
    default_client_id: str
    #: 携带 ``StoredOAuthTokens.account_id`` 的 header，供需要它的后端使用。
    account_header: str | None = None
    #: 该后端用来标识客户端的 ``User-Agent``，供在意它的后端使用。
    user_agent: str | None = None
    #: 在请求信封里与负载一起发送的字段。
    envelope_extra: dict[str, str] = field(default_factory=dict)
    #: 信封必须指明配置上存储的项目时为 True。
    envelope_needs_project: bool = False


#: 服务商键 —— 其 OAuth 后端。不在此处的服务商只有 API key 路径。
OAUTH_BACKENDS: Final[dict[str, OAuthBackend]] = {
    CHATGPT_PROVIDER: OAuthBackend(
        api_base=CHATGPT_API_BASE,
        refresh=_refresh_chatgpt,
        default_client_id=DEFAULT_CLIENT_ID,
        account_header=_ACCOUNT_HEADER,
    ),
    GOOGLE_VERTEX_PROVIDER: OAuthBackend(
        # Vertex 的端点写着调用方的项目和区域，因此 URL 是
        # 按工作区一份、存在配置上，而不是写死在这里。
        api_base=None,
        refresh=_refresh_google,
        default_client_id=_GOOGLE_CLIENT_ID,
    ),
    # Code Assist 的产品是推导出来的而不是重复列出：变体表
    # 在 ``code_assist`` 里，已经是唯一知道它们差异的地方。
    **{
        key: OAuthBackend(
            api_base=spec.api_endpoint,
            refresh=_refresh_google,
            default_client_id=spec.client_id,
            user_agent=spec.user_agent,
            envelope_extra=dict(spec.envelope_extra),
            envelope_needs_project=True,
        )
        for key, spec in CODE_ASSIST_VARIANTS.items()
    },
}


def vertex_openai_base_url(*, project: str, location: str) -> str:
    """某个项目与区域下 Vertex 的 OpenAI 兼容端点。

    Vertex 在这条路径上说 OpenAI chat-completions 协议，正因如此
    Google 认证的配置可以复用 OpenAI 垫片，而不必
    自带一套服务商实现。
    """
    if not project.strip() or not location.strip():
        raise CredentialError(
            "MISSING_VERTEX_TARGET", "a Vertex endpoint needs both a project and a location"
        )
    host = f"https://{location}-aiplatform.googleapis.com"
    return f"{host}/v1/projects/{project}/locations/{location}/endpoints/openapi"


class ResolvedCredential(BaseModel):
    """服务商所需的一切，无论工作区以哪种方式认证。"""

    model_config = ConfigDict(frozen=True)

    provider: str
    api_key: str | None
    base_url: str | None
    extra_headers: dict[str, str] = {}
    #: 后端希望放在请求体、负载之外的字段 ——
    #: Code Assist 把 Gemini 请求包进一个指明项目的信封。对每个
    #: 只是直接发负载的服务商这里为空。
    extra_body: dict[str, object] = {}


class CredentialError(Exception):
    """存储的凭证无法使用，需要重新认证。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def oauth_backend(provider: str) -> OAuthBackend:
    """返回 ``provider`` 的 OAuth 后端；没有则抛出。"""
    backend = OAUTH_BACKENDS.get(provider.strip().lower())
    if backend is None:
        raise CredentialError(
            "OAUTH_UNSUPPORTED",
            f"provider {provider!r} has no OAuth backend but the stored config carries tokens",
        )
    return backend


async def resolve_credential(
    client: httpx.AsyncClient | None,
    *,
    provider: str,
    api_key: str | None,
    base_url: str | None,
    oauth_tokens_json: str | None,
    config: dict[str, object] | None = None,
    client_id: str | None = None,
    client_secret: str | None = None,
) -> tuple[ResolvedCredential, str | None]:
    """返回调用参数，以及需要持久化的 token 块（或 ``None``）。

    粘贴密钥的配置解析为它自己。OAuth 配置解析为其
    access token 作 bearer、其后端端点作 base URL，以及
    后端的账号 header —— token 到期或临近到期时先刷新，
    这就是该路径需要 ``client`` 的原因。

    ``client_id`` 覆盖后端默认值，供运行自己客户端
    注册的运维使用。
    """
    if oauth_tokens_json is None:
        return (
            ResolvedCredential(provider=provider, api_key=api_key, base_url=base_url),
            None,
        )

    backend = oauth_backend(provider)
    stored = StoredOAuthTokens.model_validate_json(oauth_tokens_json)
    persist: str | None = None

    if needs_refresh(stored.expires_at):
        if stored.refresh_token is None:
            raise CredentialError(
                "REFRESH_IMPOSSIBLE",
                "the stored credential has no refresh token; sign in again",
            )
        if client is None:
            raise CredentialError(
                "REFRESH_UNAVAILABLE",
                "the credential needs refreshing but no HTTP client was supplied",
            )
        stored = await refresh_stored(
            client,
            stored,
            client_id=client_id,
            client_secret=client_secret,
            backend=backend,
        )
        persist = stored.model_dump_json()

    headers: dict[str, str] = {}
    if backend.account_header and stored.account_id:
        headers[backend.account_header] = stored.account_id
    if backend.user_agent:
        headers["User-Agent"] = backend.user_agent

    extra_body: dict[str, object] = dict(backend.envelope_extra)
    if backend.envelope_needs_project:
        project = (config or {}).get("project")
        if not isinstance(project, str) or not project:
            raise CredentialError(
                "MISSING_PROJECT",
                f"provider {provider!r} needs the project its sign-in discovered; sign in again",
            )
        extra_body["project"] = project

    return (
        ResolvedCredential(
            provider=provider,
            api_key=stored.access_token,
            base_url=base_url or backend.api_base,
            extra_headers=headers,
            extra_body=extra_body,
        ),
        persist,
    )


async def refresh_stored(
    client: httpx.AsyncClient,
    stored: StoredOAuthTokens,
    *,
    client_id: str | None = None,
    client_secret: str | None = None,
    backend: OAuthBackend | None = None,
) -> StoredOAuthTokens:
    """刷新 token 集合，保留响应没有替换掉的部分。"""
    if stored.refresh_token is None:
        raise CredentialError(
            "REFRESH_IMPOSSIBLE", "the stored credential has no refresh token; sign in again"
        )
    backend = backend or OAUTH_BACKENDS[CHATGPT_PROVIDER]
    fresh = await backend.refresh(
        client,
        client_id=client_id or backend.default_client_id,
        client_secret=client_secret,
        refresh_token=stored.refresh_token,
    )
    return StoredOAuthTokens(
        access_token=fresh.access_token,
        refresh_token=fresh.refresh_token or stored.refresh_token,
        id_token=fresh.id_token or stored.id_token,
        expires_at=fresh.expires_at,
        account_id=fresh.account_id or stored.account_id,
        email=fresh.email or stored.email,
    )
