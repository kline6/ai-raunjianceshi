"""AgentDefinition ORM 模型 —— 工作区作用域的自定义 agent 插件定义（M8）。

一行存储某个工作区注册的 agent 插件的原始 YAML spec。
解析出的 ``spec_version`` 被反规范化，用于快速排序/过滤。
通过 ``is_active`` 软删除；唯一约束防止每个工作区出现重复的活跃名称。
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id


class AgentDefinition(Base, TimestampMixin):
    """工作区作用域的自定义 agent 插件定义。"""

    __tablename__ = "agent_definitions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    spec_yaml: Mapped[str] = mapped_column(Text, nullable=False)
    spec_version: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # TimestampMixin 提供 created_at / updated_at

    __table_args__ = (
        # 部分唯一索引：每个（workspace, name）只允许一个活跃定义。
        # 以带 postgresql_where 的纯 DDL Index 实现，于是被停用的行
        #（is_active=False）不会阻塞同名重新注册。
        Index(
            "uq_agent_definitions_workspace_active_name",
            "workspace_id",
            "name",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index("ix_agent_definitions_workspace_id", "workspace_id"),
        Index("ix_agent_definitions_name", "name"),
    )
