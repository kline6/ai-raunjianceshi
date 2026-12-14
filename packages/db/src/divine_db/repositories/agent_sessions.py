"""AgentSession 仓储（M3-5）—— 携带可复现性的会话记录。

每个会话持久化实际使用的 ``model_id``、``provider``、``prompt_version_id``、
``seed`` 与 ``temperature``，以及完成时汇总的 ``cost_usd`` / token 计数。
消息 + 工具调用挂在会话下以便回放（docs/AI_AGENT.md
§13）。

"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import select
from divine_db.models.agent import AgentMessage, AgentSession, AgentToolCall
from divine_db.repositories.base import AsyncRepository
from divine_shared.domain.enums import AgentSessionKind, MessageRole

if TYPE_CHECKING:
    from decimal import Decimal


class AgentSessionCreate(BaseModel):
    workspace_id: str
    kind: AgentSessionKind
    model_id: str
    provider: str
    user_id: uuid.UUID | None = None
    prompt_version_id: str | None = None
    seed: int | None = None
    temperature: float | None = None
    status: str = "active"
    metadata_json: dict[str, object] | None = None


class AgentSessionUpdate(BaseModel):
    status: str | None = None
    completed_at: datetime | None = None


class AgentSessionRepo(AsyncRepository[AgentSession, AgentSessionCreate, AgentSessionUpdate]):
    model = AgentSession

    async def complete(
        self,
        session_id: str,
        *,
        cost_usd: Decimal | None = None,
        tokens_in: int = 0,
        tokens_out: int = 0,
        status: str = "completed",
    ) -> AgentSession | None:
        """结束一个会话：写入总计、状态与 ``completed_at``。"""
        row = await self.get_by_id(session_id)
        if row is None:
            return None
        row.status = status
        row.cost_usd = cost_usd
        row.tokens_in = tokens_in
        row.tokens_out = tokens_out
        row.completed_at = datetime.now(tz=UTC)
        await self.session.flush()
        return row

    async def add_message(
        self,
        session_id: str,
        *,
        role: MessageRole,
        content: str,
        metadata: dict[str, object] | None = None,
    ) -> AgentMessage:
        msg = AgentMessage(
            session_id=session_id, role=role, content=content, metadata_json=metadata
        )
        self.session.add(msg)
        await self.session.flush()
        return msg

    async def add_tool_call(
        self,
        message_id: str,
        *,
        tool_name: str,
        tool_input: dict[str, object],
        mcp_provider: str | None = None,
        output: dict[str, object] | None = None,
        status: str = "running",
        duration_ms: int | None = None,
        error_msg: str | None = None,
    ) -> AgentToolCall:
        call = AgentToolCall(
            message_id=message_id,
            tool_name=tool_name,
            mcp_provider=mcp_provider,
            input=tool_input,
            output=output,
            status=status,
            duration_ms=duration_ms,
            error_msg=error_msg,
        )
        self.session.add(call)
        await self.session.flush()
        return call

    async def list_messages(self, session_id: str) -> list[AgentMessage]:
        stmt = (
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id)
            .order_by(AgentMessage.created_at.asc(), AgentMessage.id.asc())
        )
        return list((await self.session.scalars(stmt)).all())

    async def get_pending_tool_call(self, call_id: str, *, session_id: str) -> AgentToolCall | None:
        """当 ``call_id`` 属于 ``session_id`` 时返回该 ``pending`` 工具调用的 ``call_id``。

        与 ``agent_messages`` 的 join 把查找限定在本对话内，于是
        审批无法引用另一个会话或工作区的待处理调用。
        非 pending 的行（已执行 / 已拒绝）返回 ``None`` ——
        审批令牌是一次性的。

        """
        stmt = (
            select(AgentToolCall)
            .join(AgentMessage, AgentMessage.id == AgentToolCall.message_id)
            .where(
                AgentToolCall.id == call_id,
                AgentMessage.session_id == session_id,
                AgentToolCall.status == "pending",
            )
        )
        row: AgentToolCall | None = await self.session.scalar(stmt)
        return row

    async def settle_tool_call(
        self,
        call_id: str,
        *,
        status: str,
        output: dict[str, object] | None = None,
        error_msg: str | None = None,
    ) -> None:
        """执行完成后把待处理的工具调用移到终态。"""
        row = await self.session.get(AgentToolCall, call_id)
        if row is None:
            return
        row.status = status
        row.output = output
        row.error_msg = error_msg
        await self.session.flush()
