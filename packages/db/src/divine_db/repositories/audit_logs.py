"""AuditLog 仓储 —— 只追加的变更日志。

``before`` / ``after`` 快照被折进模型的 ``metadata_json``
列（``{"before": ..., "after": ...}``），因为该表没有专门的
diff 列（docs/DATA_MODEL.md §3.11）。

"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import Row, select
from divine_db.models.audit import AuditLog
from divine_db.models.user import User
from divine_db.repositories.base import AsyncRepository

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from sqlalchemy.orm import InstrumentedAttribute


class AuditLogCreate(BaseModel):
    workspace_id: str
    action: str
    resource_type: str
    resource_id: str
    user_id: uuid.UUID | None = None
    metadata_json: dict[str, object] | None = None
    ip_address: str | None = None
    user_agent: str | None = None


class AuditLogUpdate(BaseModel):
    """审计行不可变 —— 没有可更新的字段。"""


class AuditLogRepo(AsyncRepository[AuditLog, AuditLogCreate, AuditLogUpdate]):
    model = AuditLog

    async def list_by_workspace(
        self,
        workspace_id: str,
        *,
        cursor: tuple[datetime, str] | None = None,
        limit: int = 20,
    ) -> tuple[Sequence[AuditLog], tuple[datetime, str] | None]:
        stmt = select(AuditLog).where(AuditLog.workspace_id == workspace_id)
        if cursor is not None:
            cursor_ts, cursor_id = cursor
            stmt = stmt.where(
                (AuditLog.created_at < cursor_ts)
                | ((AuditLog.created_at == cursor_ts) & (AuditLog.id < cursor_id))
            )
        stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1)

        rows = list((await self.session.scalars(stmt)).all())
        if len(rows) > limit:
            page = rows[:limit]
            last = page[-1]
            next_cursor: tuple[datetime, str] | None = (last.created_at, last.id)
        else:
            page = rows
            next_cursor = None
        return page, next_cursor

    async def list_paginated_filtered(
        self,
        *,
        workspace_id: str,
        cursor: tuple[datetime, str] | None = None,
        action_pattern: str | None = None,
        resource_type: str | None = None,
        user_id: uuid.UUID | None = None,
        from_ts: datetime | None = None,
        to_ts: datetime | None = None,
        limit: int = 50,
    ) -> tuple[Sequence[Row[tuple[AuditLog, str | None]]], tuple[datetime, str] | None]:
        """游标分页的工作区审计列表，带完整的 M1d-27 过滤集。

        ``action_pattern`` 是已翻译好的 SQL ``LIKE`` 模式（调用方
        把 ``integration.*`` glob 转成 ``integration.%``）。``from_ts`` 与
        ``to_ts`` 是含端点的 datetime 边界。join ``users`` 以呈现
        操作者邮箱；返回 ``Row[(AuditLog, email_or_None)]`` 对，
        于是调用方不必再跑第二次查询。

        """
        # ``User`` 从 FastAPI-Users 基类继承 ``email``，该基类把这个
        # 属性在 ORM mixin 上标注为普通 ``str`` —— 运行时 SQLAlchemy
        # 会把它重绑为 ``InstrumentedAttribute``。这个 cast 让 mypy 满意，
        # 又不必在每个列引用上撒 ``# type: ignore``。
        # 外连接使结果行中的 email 列可为空。
        user_email_col: InstrumentedAttribute[str | None] = User.__table__.c.email  # type: ignore[assignment]
        user_id_col: InstrumentedAttribute[uuid.UUID] = User.__table__.c.id  # type: ignore[assignment]
        stmt = (
            select(AuditLog, user_email_col)
            .outerjoin(User, AuditLog.user_id == user_id_col)
            .where(AuditLog.workspace_id == workspace_id)
        )
        if cursor is not None:
            cursor_ts, cursor_id = cursor
            stmt = stmt.where(
                (AuditLog.created_at < cursor_ts)
                | ((AuditLog.created_at == cursor_ts) & (AuditLog.id < cursor_id))
            )
        if action_pattern is not None:
            # 模式里已含 SQL 通配符（% / _）。转义字面反斜杠，
            # 保证 ``\%`` / ``\_`` 仍按转义生效（Postgres 默认行为）。
            stmt = stmt.where(AuditLog.action.like(action_pattern, escape="\\"))
        if resource_type is not None:
            stmt = stmt.where(AuditLog.resource_type == resource_type)
        if user_id is not None:
            stmt = stmt.where(AuditLog.user_id == user_id)
        if from_ts is not None:
            stmt = stmt.where(AuditLog.created_at >= from_ts)
        if to_ts is not None:
            stmt = stmt.where(AuditLog.created_at <= to_ts)

        stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1)

        rows = list((await self.session.execute(stmt)).all())
        if len(rows) > limit:
            page = rows[:limit]
            last_audit: AuditLog = page[-1][0]
            next_cursor: tuple[datetime, str] | None = (last_audit.created_at, last_audit.id)
        else:
            page = rows
            next_cursor = None
        return page, next_cursor

    async def list_by_workspace_filtered(
        self,
        *,
        workspace_id: str,
        action_prefix: str | None = None,
        limit: int = 20,
    ) -> Sequence[AuditLog]:
        """列出某工作区的审计行，可选按 ``action`` 前缀过滤。

        供 Dashboard 的 agent 活动流使用（``GET /audit-logs?action=agent.*``）。
        末尾的 ``.*`` / ``*`` 通配符在 ``LIKE`` 查询前被剥掉，于是
        调用方可以传规范的 glob 形式。按最新在前排序；无游标 ——
        这是一次小的有界读取（limit ≤ 100），需要时分页再补。

        """
        stmt = select(AuditLog).where(AuditLog.workspace_id == workspace_id)
        if action_prefix:
            normalized = action_prefix.rstrip("*").rstrip(".")
            if normalized:
                stmt = stmt.where(AuditLog.action.like(f"{normalized}%"))
        stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
        return (await self.session.scalars(stmt)).all()

    async def append(
        self,
        *,
        workspace_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        before: dict[str, object] | None = None,
        after: dict[str, object] | None = None,
        user_id: uuid.UUID | None = None,
        ip: str | None = None,
        ua: str | None = None,
    ) -> AuditLog:
        metadata: dict[str, object] | None = None
        if before is not None or after is not None:
            metadata = {"before": before, "after": after}
        row = AuditLog(
            workspace_id=workspace_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            user_id=user_id,
            metadata_json=metadata,
            ip_address=ip,
            user_agent=ua,
        )
        self.session.add(row)
        await self.session.flush()
        return row
