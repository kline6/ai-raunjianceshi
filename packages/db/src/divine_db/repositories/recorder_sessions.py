"""RecorderSession 仓储 —— 实时浏览器录制会话的状态（M2 Task 4）。

按工作区的查找对跨工作区 id 返回 ``None``，于是 API
层回答 404（绝不 403），调用方也无法探测其它
租户的会话。``append_event`` 重新赋值整个 ``captured_events_json`` 列表
（而不是就地修改），这样 SQLAlchemy 的变更追踪会把该 JSONB
列标脏并 flush。

"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, field_validator
from sqlalchemy import select
from divine_db.models.recorder_session import RecorderSession
from divine_db.repositories.base import AsyncRepository

if TYPE_CHECKING:
    from collections.abc import Sequence


class RecorderSessionCreate(BaseModel):
    workspace_id: str
    user_id: uuid.UUID | None = None
    project_id: str
    start_url: str
    mcp_provider: str = "playwright-mcp"
    ws_room: str
    expires_at: datetime
    status: str = "active"
    captured_events_json: list[dict[str, Any]] = []

    @field_validator("user_id", mode="before")
    @classmethod
    def _coerce_uuid(cls, v: Any) -> uuid.UUID | None:
        if not v:
            return None
        if isinstance(v, uuid.UUID):
            return v
        try:
            return uuid.UUID(str(v))
        except (ValueError, TypeError):
            return None


class RecorderSessionUpdate(BaseModel):
    status: str | None = None
    finalized_at: datetime | None = None
    finalized_case_id: str | None = None


class RecorderSessionRepo(
    AsyncRepository[RecorderSession, RecorderSessionCreate, RecorderSessionUpdate]
):
    model = RecorderSession

    async def get_by_id(
        self, id: str, *, workspace_id: str | None = None
    ) -> RecorderSession | None:
        """按 id 加载一个会话，可选限定到 ``workspace_id``。

        提供 ``workspace_id`` 时，属于其它工作区的行
        解析为 ``None``（调用方映射为 404），于是跨租户 id
        与不存在的 id 无法区分。

        """
        stmt = select(RecorderSession).where(RecorderSession.id == id)
        if workspace_id is not None:
            stmt = stmt.where(RecorderSession.workspace_id == workspace_id)
        result: RecorderSession | None = await self.session.scalar(stmt)
        return result

    async def update_status(
        self, id: str, status: str, *, workspace_id: str | None = None
    ) -> RecorderSession | None:
        """在（可选按工作区作用域的）会话上设置 ``status``。"""
        row = await self.get_by_id(id, workspace_id=workspace_id)
        if row is None:
            return None
        row.status = status
        await self.session.flush()
        return row

    async def append_event(
        self, id: str, event: dict[str, Any], *, workspace_id: str | None = None
    ) -> RecorderSession | None:
        """向 ``captured_events_json`` 追加一个捕获事件。

        重新赋值列表，使 JSONB 列被标脏（就地 ``.append``
        不会被追踪）。把同一选择器上连续的 solve_captcha
        事件合并，避免重复步骤。

        """
        row = await self.get_by_id(id, workspace_id=workspace_id)
        if row is None:
            return None
        events = list(row.captured_events_json)
        if events:
            last = events[-1]
            if (
                last.get("kind") == "solve_captcha"
                and event.get("kind") == "solve_captcha"
                and last.get("selector") == event.get("selector")
            ):
                events[-1] = event
                row.captured_events_json = events
                await self.session.flush()
                return row
        row.captured_events_json = [*events, event]
        await self.session.flush()
        return row

    async def set_events(
        self, id: str, events: list[dict[str, Any]], *, workspace_id: str | None = None
    ) -> RecorderSession | None:
        """替换 ``captured_events_json`` 中的全部捕获事件。"""
        row = await self.get_by_id(id, workspace_id=workspace_id)
        if row is None:
            return None
        row.captured_events_json = list(events)
        await self.session.flush()
        return row

    async def mark_finalized(
        self,
        id: str,
        *,
        finalized_case_id: str,
        finalized_at: datetime,
        workspace_id: str | None = None,
    ) -> RecorderSession | None:
        """把会话转为 ``finalized`` 并写入产出的用例 id。"""
        row = await self.get_by_id(id, workspace_id=workspace_id)
        if row is None:
            return None
        row.status = "finalized"
        row.finalized_case_id = finalized_case_id
        row.finalized_at = finalized_at
        await self.session.flush()
        return row

    async def list_active_expired(self, now: datetime) -> Sequence[RecorderSession]:
        """返回所有 TTL 已过但仍为 ``active`` 的会话。"""
        stmt = select(RecorderSession).where(
            RecorderSession.status == "active",
            RecorderSession.expires_at < now,
        )
        return (await self.session.scalars(stmt)).all()
