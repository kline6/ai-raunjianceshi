"""向 run_status 枚举加入 INTERRUPTED（Issue #191）。

Revision ID: 0052_add_run_status_interrupted
Revises: 0051_remove_capability_tiers
Create Date: 2026-09-18
"""

from __future__ import annotations

from alembic import op

revision: str = "0052_add_run_status_interrupted"
down_revision: str | None = "0051_remove_capability_tiers"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    bind = op.get_bind()
    # 只有 Postgres 把 run_status 存为真正的 ENUM 类型；新值加在
    # 那里。SQLite 把枚举表示为 VARCHAR，因此值会
    # 自动从应用枚举里取到，无需改动列。
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TYPE run_status ADD VALUE IF NOT EXISTS 'INTERRUPTED'")


def downgrade() -> None:
    # PostgreSQL 无法在不重建类型的情况下从枚举类型里删除值。
    pass
