"""LLMConfig 模型 —— 带加密密钥的工作区 LLM 服务商（docs/DATA_MODEL.md §4.1）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column
from divine_core.crypto import EncryptedBytes
from divine_core.oauth import StoredOAuthTokens

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.types import PortableJSON

#: ``auth_method`` 的取值。粘贴密钥，或通过 ChatGPT 登录。
AUTH_METHOD_API_KEY = "api_key"
AUTH_METHOD_OAUTH = "oauth"


class LLMConfig(Base, TimestampMixin):
    __tablename__ = "llm_configs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)

    # AES-GCM（DATA_MODEL §12）。可空，于是 ZERO 层级也能存一行无密钥配置。
    api_key_encrypted: Mapped[str | None] = mapped_column(EncryptedBytes)

    # 服务商的认证方式：粘贴密钥，或通过 ChatGPT 登录。
    auth_method: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AUTH_METHOD_API_KEY, server_default=AUTH_METHOD_API_KEY
    )
    # :class:`StoredOAuthTokens` 的 AES-GCM JSON 密文；仅 OAuth 配置设置。
    oauth_tokens_encrypted: Mapped[str | None] = mapped_column(EncryptedBytes)

    config_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, default=dict, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_llm_configs_workspace_active", "workspace_id", "is_active"),)

    @property
    def base_url(self) -> str | None:
        """从已存配置归一化得到的可选服务商 base URL。"""
        value = self.config_json.get("base_url")
        return value if isinstance(value, str) else None

    @property
    def oauth_tokens(self) -> StoredOAuthTokens | None:
        """解码后的 OAuth 令牌集合；API 密钥配置为 ``None``。"""
        blob = self.oauth_tokens_encrypted
        if not blob:
            return None
        return StoredOAuthTokens.model_validate_json(blob)
