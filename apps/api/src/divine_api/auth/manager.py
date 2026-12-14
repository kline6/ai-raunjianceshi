"""FastAPI-Users 用户管理器、认证后端与 OAuth 客户端接线。"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Request
from fastapi_users import BaseUserManager, FastAPIUsers, UUIDIDMixin
from fastapi_users.authentication import (
    AuthenticationBackend,
    BearerTransport,
    CookieTransport,
    JWTStrategy,
)
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
from divine_core import crypto
from divine_db.models.user import User
from divine_db.repositories.password_reset_requests import PasswordResetRequestRepository

from divine_api.auth.db import get_user_db
from divine_api.services.invitation_service import hash_token
from divine_api.settings import get_settings

_settings = get_settings()


class UserManager(UUIDIDMixin, BaseUserManager[User, uuid.UUID]):
    """Divine 用户管理器。M0 阶段的 on_after_* 钩子留空。"""

    reset_password_token_secret = _settings.auth_secret
    verification_token_secret = _settings.auth_secret

    async def on_after_register(self, user: User, request: Request | None = None) -> None:
        """新用户注册后触发的钩子。M0 阶段为空实现。"""
        return None

    async def on_after_forgot_password(
        self, user: User, token: str, request: Request | None = None
    ) -> None:
        """在 SMTP 可用之前，把重置令牌的元数据持久化以供超管审阅。

        重置链接本身就是持有型凭据：落库时经 ``packages/core`` 的 AES-GCM 加密（``EncryptedBytes`` 列在写入时加密）。未配置加密密钥时只持久化令牌哈希，``reset_link_encrypted`` 留 NULL——此时审阅接口返回 503。令牌与链接一律不写日志。
        """
        session = getattr(self.user_db, "session", None)
        if session is None:
            return None
        # 仅在链接能以密文落库时才持久化链接。无密钥时
        # 只存令牌哈希（链接保持 NULL）。绝不存明文。
        reset_link_encrypted: str | None = None
        if crypto.is_configured():
            reset_link_encrypted = f"{_settings.web_url}/reset-password?token={token}"
        await PasswordResetRequestRepository(session).create(
            email=user.email,
            token_hash=hash_token(token),
            reset_link_encrypted=reset_link_encrypted,
            expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
        )
        await session.commit()
        return None


async def get_user_manager(
    user_db: SQLAlchemyUserDatabase[User, uuid.UUID] = Depends(get_user_db),  # noqa: B008 —— FastAPI 依赖注入惯用法
) -> AsyncIterator[UserManager]:
    """为路由产出 UserManager 依赖。"""
    yield UserManager(user_db)


cookie_transport = CookieTransport(
    cookie_name="divine_session",
    cookie_max_age=60 * 60 * 24 * 14,  # 14 天
    # 由环境变量驱动（``DIVINE_COOKIE_SECURE``）：开发环境走明文
    # HTTP 时默认 False；生产环境置于 HTTPS 之后必须置为 True，
    # 以免会话 cookie 以明文回传。契约见 settings.cookie_secure。
    cookie_secure=_settings.cookie_secure,
    cookie_httponly=True,
    cookie_samesite="lax",
)


def get_jwt_strategy() -> JWTStrategy[User, uuid.UUID]:
    """以 DIVINE_AUTH_SECRET 为密钥的 JWT 策略。"""
    return JWTStrategy(secret=get_settings().auth_secret, lifetime_seconds=60 * 60 * 24 * 14)


auth_backend = AuthenticationBackend(
    name="cookie-jwt",
    transport=cookie_transport,
    get_strategy=get_jwt_strategy,
)


# 在同一套 JWT 策略之上再提供 Bearer 传输，使 CI 集成 / SDK 客户端
# （docs/API.md §3.1）可用 ``Authorization: Bearer <jwt>`` 认证，
# 无需依赖浏览器会话 cookie。``tokenUrl`` 指向 cookie 登录路由，
# 仅用于 OpenAPI 的认证流程文档；令牌实际由 ``get_jwt_strategy`` 签发。
bearer_transport = BearerTransport(tokenUrl="api/v1/auth/cookie/login")
bearer_backend = AuthenticationBackend(
    name="jwt-bearer",
    transport=bearer_transport,
    get_strategy=get_jwt_strategy,
)


fastapi_users = FastAPIUsers[User, uuid.UUID](get_user_manager, [auth_backend, bearer_backend])

# 便捷依赖：产出当前已认证且已激活的 User，否则 401。
current_active_user = fastapi_users.current_user(active=True)

# 可选变体：存在有效会话/bearer 时产出 User，否则产出
# ``None``（不返回 401）。供同时接受会话或 API key 的依赖使用，
# 因此缺少 cookie 时不得在 key 校验之前短路。
current_active_user_optional = fastapi_users.current_user(active=True, optional=True)
