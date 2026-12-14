"""test_cases：自动化文件/代码 + 反规范化的最近执行指针。

阶段 2（生命周期摄入）。加入：
  * ``automation_file_path`` / ``automation_code`` —— 把用例链接到它导出的
    可运行测试文件，并持久化完整生成源码供 web 的 Code 标签页使用。
  * ``last_run_id`` / ``last_run_result`` / ``last_run_at`` /
    ``last_failure_reason`` / ``last_duration_ms`` —— 反规范化的「最近一次执行」
    字段，由执行摄入服务在每次摄入执行时更新。

所有列都可空；无需回填（既有用例在下次生成/摄入
之前就是 NULL）。

Revision ID: 0040_tcm_automation_lastrun
Revises: 0039_req_defect_ws_public_id
Create Date: 2026-06-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0040_tcm_automation_lastrun"
down_revision: str | None = "0039_req_defect_ws_public_id"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "test_cases", sa.Column("automation_file_path", sa.String(length=512), nullable=True)
    )
    op.add_column("test_cases", sa.Column("automation_code", sa.Text(), nullable=True))
    op.add_column("test_cases", sa.Column("last_run_id", sa.String(length=32), nullable=True))
    op.add_column("test_cases", sa.Column("last_run_result", sa.String(length=16), nullable=True))
    op.add_column("test_cases", sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("test_cases", sa.Column("last_failure_reason", sa.Text(), nullable=True))
    op.add_column("test_cases", sa.Column("last_duration_ms", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("test_cases", "last_duration_ms")
    op.drop_column("test_cases", "last_failure_reason")
    op.drop_column("test_cases", "last_run_at")
    op.drop_column("test_cases", "last_run_result")
    op.drop_column("test_cases", "last_run_id")
    op.drop_column("test_cases", "automation_code")
    op.drop_column("test_cases", "automation_file_path")
