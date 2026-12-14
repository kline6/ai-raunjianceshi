"""WorkspacePromptOverride —— DB 支撑的按工作区提示词分叉（M5-3）。

分叉会为**单个**工作区覆盖基于文件的默认提示词（``prompts/{base_version}/{name}.md``，
见 :mod:`divine_agent.prompts.loader`）。分叉是版本化的：
每次编辑都生成新的 ``fork_version`` 行，从而保留历史；每个
``(workspace_id, prompt_name)`` 恰好一行 ``is_active``，在解析
时胜出。没有活跃分叉时文件默认始终是兜底，所以
ZERO/默认路径不变。

"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from divine_db.base import Base
from divine_db.ids import new_id


class WorkspacePromptOverride(Base):
    __tablename__ = "workspace_prompt_overrides"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    prompt_name: Mapped[str] = mapped_column(
        String(120), nullable=False
    )  # 例如 "generate-from-prd"
    base_version: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # 分叉来源的文件版本
    fork_version: Mapped[int] = mapped_column(Integer, nullable=False)  # 每个 (workspace, prompt) 一行
    content: Mapped[str] = mapped_column(Text, nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)  # 内容摘要：sha256(content)
    label: Mapped[str | None] = mapped_column(String(120))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "prompt_name",
            "fork_version",
            name="uq_workspace_prompt_overrides_ws_name_ver",
        ),
        Index(
            "ix_workspace_prompt_overrides_active",
            "workspace_id",
            "prompt_name",
            "is_active",
        ),
    )
