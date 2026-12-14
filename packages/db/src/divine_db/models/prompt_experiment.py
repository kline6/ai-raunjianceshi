"""PromptExperiment —— 两个提示词变体之间的 A/B 测试（M5-4）。

每个实验在单个工作区内让变体 A 与变体 B 针对同一个提示词比拼。变体
要么是文件默认（``*_override_id`` 为 NULL），要么是
:class:`WorkspacePromptOverride` 分叉。``split_pct`` 是路由到 B 的目标
曝光占比（0-100）；选择器是确定性的、保比例的（不用 RNG，所以
执行仍可复现）。按变体的曝光 / 成功计数会累积，于是 UI 能展示
转化率并宣布胜出者。

"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from divine_db.base import Base
from divine_db.ids import new_id


class PromptExperiment(Base):
    __tablename__ = "prompt_experiments"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    prompt_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default="active", nullable=False
    )  # 状态：active|stopped
    # NULL → 文件默认；否则是 WorkspacePromptOverride 分叉。
    variant_a_override_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspace_prompt_overrides.id", ondelete="SET NULL")
    )
    variant_b_override_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspace_prompt_overrides.id", ondelete="SET NULL")
    )
    split_pct: Mapped[int] = mapped_column(Integer, default=50, nullable=False)  # 分配给 B 的比例（%）
    a_impressions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    a_successes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    b_impressions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    b_successes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_prompt_experiments_active", "workspace_id", "prompt_name", "status"),
    )
