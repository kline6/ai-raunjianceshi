"""m5 run_steps.state_snapshot，供时间旅行差异查看器使用（M5-1）

Revision ID: 0030_m5_run_step_state_snapshot
Revises: 0029_webhook_attempts
Create Date: 2026-06-03 00:00:00.000000

向 ``run_steps`` 加入可空的 ``state_snapshot`` jsonb 列。执行器在
每个步骤之后把归一化的 MCP 工具输出（``McpToolResult.output``）持久化到这里，
使时间旅行重放端点能在完全没有 LLM 的情况下计算确定性的
逐步骤状态差异（兼容 ZERO 层级）。与
``packages/db/src/divine_db/models/run.py`` 的 ``RunStep.state_snapshot`` 一致。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0030_m5_run_step_state_snapshot"
down_revision: str | None = "0029_webhook_attempts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "run_steps",
        sa.Column("state_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("run_steps", "state_snapshot")
