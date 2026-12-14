"""RunStepLog 仓储 —— 追加 + 游标分页读取。

写入由执行器编排器按发布的事件发出；读取通过
``GET /api/v1/runs/:id/logs`` 回读相同的行。本仓储有意
保持轻量（除裸插入辅助外没有 DTO）—— 调用方掌握
seq 计数器（Redis ``INCR``），于是仓储永远不必跨 worker 协调
单调性。

"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import select
from divine_db.models.run_step_log import RunStepLog
from divine_db.repositories.base import AsyncRepository

if TYPE_CHECKING:
    from collections.abc import Sequence


class RunStepLogCreate(BaseModel):
    run_id: str
    seq: int
    message: str
    level: str = "info"
    run_step_id: str | None = None


class RunStepLogUpdate(BaseModel):
    """日志只追加；更新 DTO 存在只是为了满足 ``AsyncRepository``。"""


class RunStepLogRepo(AsyncRepository[RunStepLog, RunStepLogCreate, RunStepLogUpdate]):
    """只追加日志写入器 + 游标读取器。"""

    model = RunStepLog

    async def append(
        self,
        *,
        run_id: str,
        run_step_id: str | None,
        level: str,
        message: str,
        seq: int,
    ) -> RunStepLog:
        """插入一行 ``run_step_logs``，携带编排器的载荷。"""
        row = RunStepLog(
            run_id=run_id,
            run_step_id=run_step_id,
            seq=seq,
            level=level,
            message=message,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_after(self, run_id: str, *, cursor: int, limit: int) -> Sequence[RunStepLog]:
        """返回至多 ``limit`` 行 ``seq > cursor`` 的记录，按 seq 升序。

        ``cursor`` 是最后见到的 ``seq``；传 ``0``（默认）返回
        流的头部。升序与执行 UI 期待的屏幕追加顺序
        一致。

        """
        stmt = (
            select(RunStepLog)
            .where(RunStepLog.run_id == run_id, RunStepLog.seq > cursor)
            .order_by(RunStepLog.seq.asc())
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all()
