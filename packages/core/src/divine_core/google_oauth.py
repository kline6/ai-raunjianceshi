"""Sign in with Google 的 OAuth 协议助手，面向 Google 的认证端点。

与 :mod:`divine_core.chatgpt_oauth` 不同，这里的一切都是公开且有文档的：
Google 的「OAuth 2.0 for iOS & Desktop Apps」已安装应用流程
(https://developers.google.com/identity/protocols/oauth2/native-app)。

它有三点与 ChatGPT 流程不同，下面的形状正由此而来。

**没有 device-code 兜底。** Google 确实提供 device 流程，但只允许
用于 ``openid``/``email``/``profile``、Drive 和 YouTube 的 scope ——
``cloud-platform`` 不在名单上，所以用户在 loopback 上到不了的 Divine
部署无法使用它。替代的兜底是 :func:`parse_callback_url`：
浏览器落在一个没人监听的 ``127.0.0.1`` URL 上，用户把
地址栏粘回 Divine。

**任意 loopback 端口。** Desktop-app 客户端接受 ``http://127.0.0.1:<port>``
而无需逐个注册端口，因此监听器可以用临时端口。这就是
这里没有 ``CALLBACK_PORTS`` 对等物的原因。

**一个并不机密的 client secret。** Google 会为 Desktop-app 客户端签发
一个，而它自己的文档说该客户端「cannot keep the
``client_secret`` confidential」—— 真正保障流程的是 PKCE。它在 token
请求里仍是必需的，因此作为一个普通参数
一路传下去。

内置默认值是 Gemini CLI 自己的客户端（``google-gemini/gemini-cli``，
Apache-2.0），这正是 Sign in with Google 在运维什么都不注册的情况下
也能工作的原因 —— 与 :mod:`divine_core.chatgpt_oauth` 里 Codex
client id 的安排一致。更想用自己客户端的运维
在 ``divine_api.settings`` 里覆盖这两半。

本模块是纯协议：没有数据库、没有 FastAPI，``httpx.AsyncClient`` 由
调用方持有（因此超时、代理和测试传输也归调用方）。
"""

from __future__ import annotations

import os

from typing import TYPE_CHECKING, Final
from urllib.parse import parse_qs, urlencode, urlparse

from pydantic import BaseModel

from divine_core.oauth import OAuthError, OAuthTokens

if TYPE_CHECKING:
    import httpx

AUTH_ENDPOINT: Final = "https://accounts.google.com/o/oauth2/v2/auth"
PROJECTS_ENDPOINT: Final = "https://cloudresourcemanager.googleapis.com/v1/projects"
TOKEN_ENDPOINT: Final = "https://oauth2.googleapis.com/token"

#: Gemini CLI 的公开 Desktop-app 客户端（``packages/core/src/code_assist/oauth2.ts``）。
DEFAULT_CLIENT_ID: Final = os.getenv("DIVINE_LLM_GOOGLE_OAUTH_CLIENT_ID", "")
# 与它配对的 secret。不是通常意义上的凭证：Google 自己的文档说
# 对已安装应用来说「the client secret is obviously not treated
# as a secret」，而真正保障该流程的是 PKCE。gemini-cli 出于同样
# 理由把它放在源码里。pragma: allowlist secret
DEFAULT_CLIENT_SECRET: Final = os.getenv("DIVINE_LLM_GOOGLE_OAUTH_CLIENT_SECRET", "")

#: 以已登录用户身份调用 Google Cloud API 的 scope，外加身份信息。
CLOUD_PLATFORM_SCOPES: Final = (
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "openid",
)

_FORM: Final = {"Content-Type": "application/x-www-form-urlencoded"}
#: 提前很多就停止翻页，免得拥有上千项目的账号把请求拖住。
_MAX_PROJECT_PAGES: Final = 10


class GoogleOAuthError(OAuthError):
    """Google OAuth 流程中的某一步失败了。"""


class GoogleProject(BaseModel):
    """已登录用户可见的一个 GCP 项目。"""

    project_id: str
    name: str


def loopback_redirect_uri(port: int) -> str:
    """在已绑定端口上、供 loopback 流程使用的重定向 URI。

    Desktop-app 客户端接受 loopback 地址上的任意端口，因此这里
    什么也不校验 —— 用的是字面 IP 而不是 ``localhost``，
    因为某些客户端的防火墙会拦截解析后的名字。
    """
    if not 1 <= port <= 65535:
        raise GoogleOAuthError("BAD_PORT", f"{port} is not a usable TCP port")
    return f"http://127.0.0.1:{port}"


def build_authorize_url(
    *,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str,
    scopes: tuple[str, ...] = CLOUD_PLATFORM_SCOPES,
    endpoint: str = AUTH_ENDPOINT,
) -> str:
    """构造用户浏览器需要打开的同意 URL。

    ``access_type=offline`` 配上 ``prompt=consent`` 才会让 Google 返回
    refresh token。没有强制提示，它只在首次同意时签发一个，
    于是之前登录过的用户回来只拿到一个
    一小时后过期、且无法续期的 access token。
    """
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": " ".join(scopes),
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    return f"{endpoint}?{query}"


def parse_callback_url(url: str, *, expected_state: str) -> str:
    """从用户粘贴的回调 URL 里取出授权 code。

    用于浏览器无法在 loopback 上到达 Divine 的兜底。Google
    把拒绝报在 query string 里而不是用状态码，因此
    被拒绝的同意会到这里，而不是到 token 端点。
    """
    query = parse_qs(urlparse(url.strip()).query)

    error = query.get("error", [None])[0]
    if error:
        raise GoogleOAuthError("CONSENT_DENIED", f"Google returned {error!r}")

    state = query.get("state", [None])[0]
    if state != expected_state:
        raise GoogleOAuthError("STATE_MISMATCH", "the pasted URL belongs to a different sign-in")

    code = query.get("code", [None])[0]
    if not code:
        raise GoogleOAuthError("NO_CODE", "the pasted URL carries no authorization code")
    return code


async def exchange_code(
    client: httpx.AsyncClient,
    *,
    client_id: str,
    client_secret: str | None,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    endpoint: str = TOKEN_ENDPOINT,
) -> OAuthTokens:
    """用授权 code 换取 token。"""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret
    response = await client.post(endpoint, headers=_FORM, content=urlencode(form))
    return _tokens_or_raise(response, "CODE_EXCHANGE_FAILED")


async def refresh_tokens(
    client: httpx.AsyncClient,
    *,
    client_id: str,
    client_secret: str | None = None,
    refresh_token: str,
    endpoint: str = TOKEN_ENDPOINT,
) -> OAuthTokens:
    """刷新即将过期的 access token。

    Google 不会重新签发 refresh token，因此响应只带一个
    新的 access token —— 调用方保留自己已经存的那个。
    """
    form = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
    }
    if client_secret:
        form["client_secret"] = client_secret
    response = await client.post(endpoint, headers=_FORM, content=urlencode(form))
    return _tokens_or_raise(response, "REFRESH_FAILED")


def _tokens_or_raise(response: httpx.Response, code: str) -> OAuthTokens:
    if response.status_code >= 400:
        raise GoogleOAuthError(code, f"Google returned status {response.status_code}")
    try:
        parsed = response.json()
    except ValueError as exc:
        raise GoogleOAuthError("BAD_RESPONSE", "Google returned non-JSON") from exc
    body: dict[str, object] = parsed if isinstance(parsed, dict) else {}

    access = body.get("access_token")
    if not isinstance(access, str) or not access:
        raise GoogleOAuthError(code, "response carried no access token")

    id_token = body.get("id_token")
    refresh = body.get("refresh_token")
    expires_in = body.get("expires_in")
    return OAuthTokens(
        access_token=access,
        id_token=id_token if isinstance(id_token, str) else None,
        refresh_token=refresh if isinstance(refresh, str) else None,
        # Google 的 access token 是不透明的，所以这个时长是唯一的过期
        # 信号。
        expires_in=expires_in
        if isinstance(expires_in, int) and not isinstance(expires_in, bool)
        else None,
    )


async def list_projects(
    client: httpx.AsyncClient,
    *,
    access_token: str,
    endpoint: str = PROJECTS_ENDPOINT,
) -> list[GoogleProject]:
    """列出已登录用户可见的活跃 GCP 项目。

    一个 Google 账号对应零个或多个项目，而 token 对给哪个项目
    计费只字不提，所以到达 Vertex 的端点无法被推导 ——
    必须由人选择。这里把这个选择从自由文本框
    变成一份列表。

    当 API 被禁用或用户缺少 ``resourcemanager.projects.get`` 时
    返回 ``[]`` 而不抛异常：已经成功的登录不能
    因为读不到项目列表而失败。调用方退回到
    直接索要 id。
    """
    # httpx 在本模块是仅类型导入；错误类只有在这条路径上
    # 才在运行期需要。
    import httpx as _httpx

    projects: list[GoogleProject] = []
    page_token: str | None = None

    for _ in range(_MAX_PROJECT_PAGES):
        params = {"filter": "lifecycleState:ACTIVE"}
        if page_token:
            params["pageToken"] = page_token
        try:
            response = await client.get(
                endpoint,
                params=params,
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except _httpx.HTTPError:
            return projects
        if response.status_code >= 400:
            return projects
        try:
            body = response.json()
        except ValueError:
            return projects
        if not isinstance(body, dict):
            return projects

        for raw in body.get("projects") or []:
            if not isinstance(raw, dict):
                continue
            project_id = raw.get("projectId")
            if not isinstance(project_id, str) or not project_id:
                continue
            name = raw.get("name")
            projects.append(
                GoogleProject(
                    project_id=project_id,
                    name=name if isinstance(name, str) and name else project_id,
                )
            )

        next_token = body.get("nextPageToken")
        if not isinstance(next_token, str) or not next_token:
            break
        page_token = next_token

    return projects
