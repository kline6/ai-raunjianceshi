"""``run_step_logs`` ORM —— 持久化的执行日志行流（docs/DATA_MODEL.md §3.6 更新）。

由 :func:`divine_runner.jobs.run_test_case.run_test_case` 与 Redis pubsub
一并写入，于是历史日志行能在 Redis 保留期之后存活。
``(run_id, seq)`` 复合索引支撑游标分页的 ``GET /api/v1/runs/:id/logs`` 读
路径。``seq`` 是编排器经 Redis ``INCR`` 递增的按执行计数器。

"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from divine_db.base import Base
from divine_db.ids import new_id
from divine_db.types import UtcDateTime


class RunStepLog(Base):
    __tablename__ = "run_step_logs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    run_step_id: Mapped[str | None] = mapped_column(
        ForeignKey("run_steps.id", ondelete="CASCADE"), nullable=True
    )
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_run_step_logs_run_seq", "run_id", "seq"),)
