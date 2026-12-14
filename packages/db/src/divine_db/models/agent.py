"""agent 会话 / 消息 / 工具调用模型（docs/DATA_MODEL.md §3.9）。

可复现性字段（``provider``、``prompt_version_id``、``seed``、
``temperature``、``cost_usd``）让一次生成/诊断运行可以被重放。

``metadata`` 在 ``DeclarativeBase`` 上是保留字 → Python 属性名取
``metadata_json``，DB 列仍叫 ``metadata``。

延迟外键：``agent_sessions.prompt_version_id → prompt_versions.id``
约束在 Task 2k 迁移里添加（在 ``prompt_versions`` 存在之后）。
该列的 ``ForeignKey`` 在同一个 Task 2k 变更集里加到本模型
（即 ``prompt_version`` 模块注册时）；提前声明会让
SQLAlchemy 的 mapper 配置以 ``NoReferencedTableError`` 失败，因为
目标表还不在 metadata 里。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, Numeric, String, Text, func
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from divine_shared.domain.enums import AgentSessionKind, MessageRole

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.types import PortableJSON


class AgentSession(Base, TimestampMixin):
    __tablename__ = "agent_sessions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    kind: Mapped[AgentSessionKind] = mapped_column(
        SAEnum(AgentSessionKind, name="agent_session_kind"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    model_id: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)  # 新增
    # 新增 —— 外键约束在 Task 2k 迁移（0013）中 prompt_versions 存在之后
    # 添加；模型的 ForeignKey 在同一个 Task 2k 变更集里于此处声明。
    prompt_version_id: Mapped[str | None] = mapped_column(ForeignKey("prompt_versions.id"))
    seed: Mapped[int | None] = mapped_column(Integer)  # 新增
    temperature: Mapped[float | None] = mapped_column(Float)  # 新增
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))  # 新增
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column("metadata", PortableJSON)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_agent_sessions_workspace_kind", "workspace_id", "kind"),
        Index("ix_agent_sessions_provider", "provider"),
    )


class AgentMessage(Base, TimestampMixin):
    __tablename__ = "agent_messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[MessageRole] = mapped_column(
        SAEnum(MessageRole, name="message_role"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column("metadata", PortableJSON)

    __table_args__ = (Index("ix_agent_messages_session_id", "session_id"),)


class AgentToolCall(Base, TimestampMixin):
    __tablename__ = "agent_tool_calls"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    message_id: Mapped[str] = mapped_column(
        ForeignKey("agent_messages.id", ondelete="CASCADE"), nullable=False
    )
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    mcp_provider: Mapped[str | None] = mapped_column(String(64))  # 新增
    input: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False)
    output: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON)
    status: Mapped[str] = mapped_column(String(32), default="running", nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_msg: Mapped[str | None] = mapped_column(Text)
