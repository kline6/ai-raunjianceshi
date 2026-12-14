"""m6 diff_selection —— 无持久化 schema 变更（M6-1）

Revision ID: 0033_m6_diff_selection
Revises: 0032_m5_prompt_experiments
Create Date: 2026-06-25 00:00:00.000000

M6 的差异感知用例选择完全是请求作用域的；不需要新的
表、列或索引。本迁移是一个空操作占位，
保持 Alembic revision 链完整，使 M6 里程碑有一个
可追踪的数据库条目。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0033_m6_diff_selection"
down_revision: str | None = "0032_m5_prompt_experiments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """无 schema 变更 —— M6 状态是短暂的（请求作用域）。"""


def downgrade() -> None:
    """没有需要回滚的 schema 变更。"""
