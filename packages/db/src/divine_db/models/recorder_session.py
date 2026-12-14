"""RecorderSession —— 实时浏览器录制会话的状态（M2 Task 4）。

每个 ``POST /generators/recorder/sessions`` 一行。捕获的事件经
WebSocket 流入并累积在 ``captured_events_json``；``finalize`` 把它们
转换成 DRAFT 状态的 :class:`~divine_db.models.case.TestCase`，并写入
``finalized_case_id``。``status`` 从 ``active`` 前进到
``finalized`` / ``cancelled`` / ``expired``，且绝不会写回
``active``。

"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from divine_db.base import Base
from divine_db.ids import new_id
from divine_db.types import PortableJSON


class RecorderSession(Base):
    __tablename__ = "recorder_sessions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    start_url: Mapped[str] = mapped_column(Text, nullable=False)
    mcp_provider: Mapped[str] = mapped_column(
        String(64), nullable=False, default="playwright-mcp", server_default="playwright-mcp"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", server_default="active"
    )
    captured_events_json: Mapped[list[dict[str, Any]]] = mapped_column(
        PortableJSON, nullable=False, default=list, server_default="[]"
    )
    ws_room: Mapped[str] = mapped_column(String(120), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finalized_case_id: Mapped[str | None] = mapped_column(ForeignKey("test_cases.id"))

    __table_args__ = (Index("ix_recorder_sessions_workspace_status", "workspace_id", "status"),)

    @property
    def events(self) -> list[dict[str, Any]]:
        """captured_events_json 的便捷别名。"""
        return self.captured_events_json
