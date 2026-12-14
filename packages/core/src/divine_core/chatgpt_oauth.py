"""Sign in with ChatGPT 的 OAuth 协议助手，供 OpenAI 认证服务使用。

Divine 允许工作区通过登录 ChatGPT 而不是粘贴 API key 来认证
其 OpenAI LLM 配置。该流程不属于公开的 OpenAI 平台 API：
它只由开源 Codex CLI
（``openai/codex``、``codex-rs/login/src/*``）规定，
下面每个端点、请求体形状和状态码都照搬那份实现。

两种登录传输：

* **device code** —— 先 ``device_start`` 再轮询 ``device_poll_once``。没有本地
  监听器、没有重定向 URI，因此在 localhost 和域名后面都能用。
  认证服务自己生成 PKCE 对，所以调用方不用生成。
* **browser callback** —— ``generate_pkce`` + ``build_authorize_url``，重定向落在
  ``http://localhost:<port>/auth/callback``。端口必须是
  :data:`CALLBACK_PORTS`：客户端的重定向 URI 白名单里没有其他条目，
  因此普通应用回调路由无法使用。

两者都收敛到 ``exchange_code``。得到的凭证有两种用法：
``exchange_for_api_key`` 用 id token 换真正的 OpenAI API key（按 API
价格计费），或者把 access token 当 bearer 打 ChatGPT 后端
（消耗用户订阅）—— 与它配对的那个 header 见 :class:`OAuthTokens` 上的
``account_id``。

默认 client id 是 Codex 自己的。调用方可以覆盖，
使持有自己客户端的运维能换掉它。

本模块是纯协议：没有数据库、没有 FastAPI，``httpx.AsyncClient`` 由
调用方持有（因此超时、代理和测试传输也归调用方）。
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Final
from urllib.parse import urlencode

from pydantic import BaseModel

from divine_core.oauth import OAuthError, OAuthTokens, jwt_claims

if TYPE_CHECKING:
    import httpx

__all__ = [
    "CALLBACK_PORTS",
    "DEFAULT_CLIENT_ID",
    "DEVICE_CODE_TTL",
    "DEVICE_VERIFICATION_URL",
    "ISSUER",
    "ChatGptOAuthError",
    "ChatGptTokens",
    "DeviceCode",
    "build_authorize_url",
    "callback_redirect_uri",
    "device_poll_once",
    "device_redirect_uri",
    "device_start",
    "exchange_code",
    "exchange_for_api_key",
    "refresh_tokens",
]

ISSUER: Final = "https://auth.openai.com"
#: Codex CLI 的公开 client id（``codex-rs/login/src/auth/manager.rs``）。
DEFAULT_CLIENT_ID: Final = "app_EMoamEEZ73f0CkXaXp7hrann"
#: 客户端重定向 URI 白名单里唯一的端口。1457 曾经作为
#: 备用被提供，但客户端从未注册它，于是 1455 被占用时
#: 会在交换环节变成 ``redirect_uri_mismatch``，而不是在浏览器
#: 打开之前给出干净的「端口被占用」。
CALLBACK_PORTS: Final = (1455,)
#: 用户输入 device code 的页面。
DEVICE_VERIFICATION_URL: Final = f"{ISSUER}/codex/device"

_SCOPE: Final = "openid profile email offline_access api.connectors.read api.connectors.invoke"
_ID_TOKEN_TYPE: Final = "urn:ietf:params:oauth:token-type:id_token"
_TOKEN_EXCHANGE_GRANT: Final = "urn:ietf:params:oauth:grant-type:token-exchange"
_AUTH_CLAIM: Final = "https://api.openai.com/auth"
#: device code 有效期 15 分钟。
DEVICE_CODE_TTL: Final = timedelta(minutes=15)

_FORM: Final = {"Content-Type": "application/x-www-form-urlencoded"}
_JSON: Final = {"Content-Type": "application/json"}
# 对尚未批准的 device code，认证服务以 403/404 作答。
_DEVICE_PENDING: Final = frozenset({403, 404})


class ChatGptOAuthError(OAuthError):
    """ChatGPT OAuth 流程中的某一步失败了。"""


class ChatGptTokens(OAuthTokens):
    """ChatGPT token 集合 —— OpenAI 的 id token 携带账号 id。"""

    @property
    def account_id(self) -> str | None:
        """``chatgpt_account_id`` —— ``chatgpt-account-id`` 请求头。"""
        if self.id_token is None:
            return None
        auth = jwt_claims(self.id_token).get(_AUTH_CLAIM)
        if not isinstance(auth, dict):
            return None
        value = auth.get("chatgpt_account_id")
        return value if isinstance(value, str) else None


class DeviceCode(BaseModel):
    """等待用户在浏览器中批准的 device 授权。"""

    device_auth_id: str
    user_code: str
    interval_s: int
    verification_url: str = DEVICE_VERIFICATION_URL


def callback_redirect_uri(port: int) -> str:
    """浏览器流程的重定向 URI。拒绝不在白名单内的端口。"""
    if port not in CALLBACK_PORTS:
        raise ChatGptOAuthError(
            "PORT_NOT_ALLOWED",
            f"redirect port {port} is not in the client's allow-list {CALLBACK_PORTS}",
        )
    return f"http://localhost:{port}/auth/callback"


def build_authorize_url(
    *,
    client_id: str = DEFAULT_CLIENT_ID,
    redirect_uri: str,
    code_challenge: str,
    state: str,
    issuer: str = ISSUER,
) -> str:
    """构造用户浏览器需要打开的 ``/oauth/authorize`` URL。"""
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": _SCOPE,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "id_token_add_organizations": "true",
            # 客户端注册的是简化流程；没有这一项，
            # 签发方会走旧的同意路径，而它交回的 code
            # 不是这个重定向能交换的。
            "codex_cli_simplified_flow": "true",
            "state": state,
        }
    )
    return f"{issuer.rstrip('/')}/oauth/authorize?{query}"


async def exchange_code(
    client: httpx.AsyncClient,
    *,
    client_id: str = DEFAULT_CLIENT_ID,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    issuer: str = ISSUER,
) -> ChatGptTokens:
    """用授权 code 换取 token（两种传输都在此收敛）。"""
    response = await client.post(
        f"{issuer.rstrip('/')}/oauth/token",
        headers=_FORM,
        content=urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": code_verifier,
            }
        ),
    )
    return _tokens_or_raise(response, "CODE_EXCHANGE_FAILED")


async def refresh_tokens(
    client: httpx.AsyncClient,
    *,
    client_id: str = DEFAULT_CLIENT_ID,
    client_secret: str | None = None,
    refresh_token: str,
    issuer: str = ISSUER,
) -> ChatGptTokens:
    """刷新即将过期的 access token。该端点收 JSON，不收表单。

    ``client_secret`` 被接收但被忽略：OpenAI 的已安装应用客户端是
    公开的，不发它。它存在是为了让这里和 Google 刷新共用同一个
    签名，正因如此凭证后端可以同时持有两者。
    """
    response = await client.post(
        f"{issuer.rstrip('/')}/oauth/token",
        headers=_JSON,
        json={
            "client_id": client_id,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            # 再次申请同样的 scope：不指定任何 scope 的刷新会被
            # 按签发方决定保留的内容签发，这就是一个本来可用的
            # 登录在轮换后悄悄丢掉 `api.connectors.invoke` 的原因。
            "scope": _SCOPE,
        },
    )
    return _tokens_or_raise(response, "REFRESH_FAILED")


async def exchange_for_api_key(
    client: httpx.AsyncClient,
    *,
    client_id: str = DEFAULT_CLIENT_ID,
    id_token: str,
    issuer: str = ISSUER,
) -> str:
    """用 id token 换取真正的 OpenAI API key（按 API 价格计费）。"""
    response = await client.post(
        f"{issuer.rstrip('/')}/oauth/token",
        headers=_FORM,
        content=urlencode(
            {
                "grant_type": _TOKEN_EXCHANGE_GRANT,
                "client_id": client_id,
                "requested_token": "openai-api-key",
                "subject_token": id_token,
                "subject_token_type": _ID_TOKEN_TYPE,
            }
        ),
    )
    if response.status_code >= 400:
        raise ChatGptOAuthError(
            "API_KEY_EXCHANGE_FAILED",
            f"api key exchange failed with status {response.status_code}",
        )
    key = _body(response).get("access_token")
    if not isinstance(key, str) or not key:
        raise ChatGptOAuthError("API_KEY_EXCHANGE_FAILED", "response carried no api key")
    return key


async def device_start(
    client: httpx.AsyncClient,
    *,
    client_id: str = DEFAULT_CLIENT_ID,
    issuer: str = ISSUER,
) -> DeviceCode:
    """申请一个用户在 :data:`DEVICE_VERIFICATION_URL` 批准的 device code。"""
    response = await client.post(
        f"{issuer.rstrip('/')}/api/accounts/deviceauth/usercode",
        headers=_JSON,
        json={"client_id": client_id},
    )
    if response.status_code >= 400:
        raise ChatGptOAuthError(
            "DEVICE_START_FAILED",
            f"device code request failed with status {response.status_code}",
        )
    body = _body(response)
    device_auth_id = body.get("device_auth_id")
    # 服务端对这个键的拼法有过两种。
    user_code = body.get("user_code") or body.get("usercode")
    if not isinstance(device_auth_id, str) or not isinstance(user_code, str):
        raise ChatGptOAuthError("DEVICE_START_FAILED", "response carried no device code")
    return DeviceCode(
        device_auth_id=device_auth_id,
        user_code=user_code,
        # 以字符串到达；缺失时回退到一个体面的默认值。
        interval_s=_as_int(body.get("interval"), default=5),
    )


async def device_poll_once(
    client: httpx.AsyncClient,
    *,
    device: DeviceCode,
    issuer: str = ISSUER,
) -> tuple[str, str] | None:
    """轮询一次批准状态。

    用户批准后返回 ``(authorization_code, code_verifier)`` ——
    该传输的 PKCE 对由认证服务生成 —— 若 code 仍在待批则返回
    ``None``。硬失败会抛异常。
    """
    response = await client.post(
        f"{issuer.rstrip('/')}/api/accounts/deviceauth/token",
        headers=_JSON,
        json={"device_auth_id": device.device_auth_id, "user_code": device.user_code},
    )
    if response.status_code in _DEVICE_PENDING:
        return None
    if response.status_code >= 400:
        raise ChatGptOAuthError(
            "DEVICE_POLL_FAILED",
            f"device auth failed with status {response.status_code}",
        )
    body = _body(response)
    code = body.get("authorization_code")
    verifier = body.get("code_verifier")
    if not isinstance(code, str) or not isinstance(verifier, str):
        raise ChatGptOAuthError("DEVICE_POLL_FAILED", "approval carried no authorization code")
    return code, verifier


def device_redirect_uri(issuer: str = ISSUER) -> str:
    """device code 授权码签发时对应的重定向 URI。"""
    return f"{issuer.rstrip('/')}/deviceauth/callback"


def _body(response: httpx.Response) -> dict[str, object]:
    try:
        parsed = response.json()
    except ValueError as exc:
        raise ChatGptOAuthError("BAD_RESPONSE", "auth service returned non-JSON") from exc
    return parsed if isinstance(parsed, dict) else {}


def _tokens_or_raise(response: httpx.Response, code: str) -> ChatGptTokens:
    if response.status_code >= 400:
        raise ChatGptOAuthError(code, f"auth service returned status {response.status_code}")
    body = _body(response)
    access = body.get("access_token")
    if not isinstance(access, str) or not access:
        raise ChatGptOAuthError(code, "response carried no access token")
    id_token = body.get("id_token")
    refresh = body.get("refresh_token")
    return ChatGptTokens(
        access_token=access,
        id_token=id_token if isinstance(id_token, str) else None,
        refresh_token=refresh if isinstance(refresh, str) else None,
    )


def _as_int(value: object, *, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default
