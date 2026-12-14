"""程序化 API 密钥的业务逻辑。

负责令牌生成、哈希与审计。令牌在此处铸造、哈希，
并只向调用方返回一次；只有哈希进入数据库。
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import write_audit
from divine_db.models.api_key import ApiKey
from divine_db.repositories.api_keys import ApiKeyRepo

# 用户可见的令牌形状：sk_divine_<43 个 url-safe 字符>。前缀（head）以
# 非机密方式存储，使界面无需完整值即可识别某个密钥。
_TOKEN_BYTES = 32
_PREFIX_LEN = 15  # "sk_divine_"（11 个字符）+ 4 个字符
KEY_PREFIX = "sk_divine_"


def hash_token(token: str) -> str:
    """SHA-256 十六进制摘要——密钥唯一被存储的表示。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token() -> tuple[str, str, str]:
    """为一个新密钥返回 ``(token, prefix, key_hash)``。"""
    token = KEY_PREFIX + secrets.token_urlsafe(_TOKEN_BYTES)
    return token, token[:_PREFIX_LEN], hash_token(token)


async def create_api_key(
    session: AsyncSession,
    *,
    workspace_id: str,
    user_id: str,
    name: str,
    expires_in_days: int | None = None,
) -> tuple[ApiKey, str]:
    """创建一个密钥；返回该行以及明文令牌（仅展示一次）。"""
    token, prefix, key_hash = generate_token()
    expires_at = (
        datetime.now(UTC) + timedelta(days=expires_in_days) if expires_in_days is not None else None
    )
    created_by = uuid.UUID(user_id)
    row = await ApiKeyRepo(session).create(
        workspace_id=workspace_id,
        name=name,
        key_prefix=prefix,
        key_hash=key_hash,
        key_encrypted=token,
        created_by=created_by,
        expires_at=expires_at,
    )
    await write_audit(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        action="api_key.create",
        resource_type="api_key",
        resource_id=row.id,
        metadata={"name": name, "key_prefix": prefix},
    )
    return row, token


async def list_api_keys(
    session: AsyncSession, workspace_id: str, created_by: str | None = None
) -> Sequence[ApiKey]:
    """列出活跃密钥；``created_by`` 收窄为某个成员自己的密钥。"""
    owner = uuid.UUID(created_by) if created_by is not None else None
    return await ApiKeyRepo(session).list_active(workspace_id, created_by=owner)


async def revoke_api_key(
    session: AsyncSession,
    *,
    workspace_id: str,
    user_id: str,
    key_id: str,
    owner_id: str | None = None,
) -> ApiKey | None:
    """撤销一个密钥；``owner_id``（非管理员调用方会被设置）把
        撤销限制在调用方自己创建的密钥上。当密钥在该工作区不存在
        或不属于调用方时返回 ``None``。
    """
    owner = uuid.UUID(owner_id) if owner_id is not None else None
    row = await ApiKeyRepo(session).revoke(workspace_id, key_id, created_by=owner)
    if row is None:
        return None
    await write_audit(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        action="api_key.revoke",
        resource_type="api_key",
        resource_id=row.id,
        metadata={"key_prefix": row.key_prefix},
    )
    return row


async def authenticate(session: AsyncSession, token: str) -> ApiKey | None:
    """从明文令牌解析出有效密钥，并更新 ``last_used_at``。

        未知/已撤销/已过期的密钥返回 ``None``（调用方映射为 401）。
    """
    if not token.startswith(KEY_PREFIX):
        return None
    repo = ApiKeyRepo(session)
    row = await repo.get_active_by_hash(hash_token(token))
    if row is None:
        return None
    await repo.touch_last_used(row)
    return row
