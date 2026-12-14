"""Divine 所有可登录服务商共享的 OAuth 基元。

它们最初长在 ``chatgpt_oauth`` 里，因为当时只有 ChatGPT 有这些
东西。它们并不专属于 ChatGPT：PKCE、JWT claim 读取、
刷新窗口和持久化的 token 形状，无论 token 来自哪里都一样，
让第二个服务商去复制它们就是错误的那种
重复。

留在服务商自己模块里的是真正不同的部分：它的端点、
它的 client id、它的错误类型，以及只有它才知道怎么读的 claim。

过期是唯一的微妙处。OpenAI 的 access token 是带 ``exp`` 的 JWT，因此
过期时间可以从 token 本身读出。Google 的 access token 是不透明的
（``ya29.…``），过期时间只会作为 ``expires_in`` 随它一起到达 ——
这就是 :class:`OAuthTokens` 在解析时快照 ``received_at``、
而不是在每次读取时惰性计算截止时间的原因 —— 后者会让每次访问
都把截止时间往后推。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Final

from pydantic import BaseModel, Field

#: 提前这么久刷新，与 Codex 的窗口一致。
REFRESH_WINDOW: Final = timedelta(minutes=5)


class OAuthError(Exception):
    """OAuth 流程中的某一步失败了。``code`` 是面向 API 的错误码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def jwt_claims(token: str) -> dict[str, object]:
    """不校验签名地 base64url 解码 JWT 载荷。

    token 总是从 token 端点经 TLS 直接到达，因此
    本地验签不会增加任何保障 —— Codex 也以同样方式读 claim。
    无法解析的内容返回 ``{}``，这同样覆盖不透明的
    （非 JWT）access token。
    """
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    payload = parts[1]
    payload += "=" * (-len(payload) % 4)
    try:
        decoded = json.loads(base64.urlsafe_b64decode(payload))
    except (binascii.Error, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def needs_refresh(expires_at: datetime | None, *, now: datetime | None = None) -> bool:
    """token 缺少过期时间、或在窗口内即将过期时为 True。"""
    if expires_at is None:
        return True
    return expires_at - (now or datetime.now(tz=UTC)) <= REFRESH_WINDOW


def generate_pkce() -> tuple[str, str]:
    """为 S256 方法返回 ``(code_verifier, code_challenge)``。"""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).rstrip(b"=").decode()
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class OAuthTokens(BaseModel):
    """一次 token 端点调用返回的 token。

    刷新响应可能省略字段，因此只有 ``access_token`` 是必需的；
    调用方把返回内容合并到已存储的内容上。
    """

    access_token: str
    id_token: str | None = None
    refresh_token: str | None = None
    #: 以秒计的有效期，供 access token 不是 JWT 的服务商使用。
    expires_in: int | None = None
    #: 该响应被解析的时刻 —— ``expires_in`` 从它开始计。
    received_at: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))

    @property
    def expires_at(self) -> datetime | None:
        """过期时间取自 access token 的 ``exp`` claim，否则取自 ``expires_in``。"""
        exp = jwt_claims(self.access_token).get("exp")
        if isinstance(exp, int | float) and not isinstance(exp, bool):
            return datetime.fromtimestamp(float(exp), tz=UTC)
        if self.expires_in is not None:
            return self.received_at + timedelta(seconds=self.expires_in)
        return None

    @property
    def account_id(self) -> str | None:
        """后端作为 header 发送的账号标识符，若它需要的话。

        需要的服务商会覆盖它；``None`` 表示后端
        仅凭 bearer token 识别账号。
        """
        return None

    @property
    def email(self) -> str | None:
        """已登录账号的邮箱，作为提示展示给用户。"""
        if self.id_token is None:
            return None
        value = jwt_claims(self.id_token).get("email")
        return value if isinstance(value, str) else None


class StoredOAuthTokens(BaseModel):
    """持久化形态的 token 集合（``llm_configs.oauth_tokens_encrypted``）。

    与 :class:`OAuthTokens` 不同 —— 那是单次 token 端点
    响应的内容：这里是合并后的持久视图，外加上
    已从中提取的 claim，因此读凭证永不重新解析 JWT。
    """

    access_token: str
    refresh_token: str | None = None
    id_token: str | None = None
    expires_at: datetime | None = None
    #: 账号 header 值，供需要它的后端使用（例如 ChatGPT）。
    account_id: str | None = None
    #: 已登录账号，作为提示展示给管理员。
    email: str | None = None
