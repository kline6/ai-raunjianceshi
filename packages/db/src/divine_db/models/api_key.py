"""用于 MCP / SDK / CI 访问的程序化 API 密钥（docs/DATA_MODEL.md §3.x）。

一个密钥把某台机器（AI IDE 的 MCP 客户端、CLI、CI 任务）认证到
单个工作区的 API 面，替代人类用户的 session JWT。

安全模型：密钥是高熵随机令牌（``sk_divine_<43 chars>``），
在创建时只向用户显示一次。库里只存它的 SHA-256 哈希，所以
数据库泄漏也无法还原出可用密钥。``key_prefix`` 保留一段短的、非机密的头部
（``sk_divine_ab12``），供管理界面识别密钥。这是单向
哈希（不是 AES-GCM），因为我们从不需要把密钥读回来 —— 只需校验它。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from divine_core.crypto import EncryptedBytes

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id


class ApiKey(Base, TimestampMixin):
    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # 非机密的展示头部，例如 "sk_divine_ab12"。
    key_prefix: Mapped[str] = mapped_column(String(20), nullable=False)
    # 完整令牌的 SHA-256 十六进制摘要 —— 认证路径用。
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # 完整令牌，AES-GCM 加密，好让管理员能从 UI 里再次复制。仅
    # 由（管理员门禁的）列表界面读取；0043 之前创建的密钥为 NULL。
    key_encrypted: Mapped[str | None] = mapped_column(EncryptedBytes)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_api_keys_workspace", "workspace_id"),
        Index("ux_api_keys_key_hash", "key_hash", unique=True),
    )
