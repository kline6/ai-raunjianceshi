"""向 target_kind 枚举加入 FE_DESKTOP（M14 桌面测试）。

Revision ID: 0048_fe_desktop_target_kind
Revises: 0047_testing_intelligence
Create Date: 2026-08-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0048_fe_desktop_target_kind"
down_revision: str | None = "0047_testing_intelligence"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    bind = op.get_bind()
    # 只有 Postgres 把 target_kind 存为真正的 ENUM 类型；新值加在
    # 那里。SQLite 把枚举表示为 VARCHAR CHECK 约束，因此值
    # 会自动从应用枚举里取到 —— 无需改动。
    if bind.dialect.name == "postgresql":
        try:
            op.execute("ALTER TYPE target_kind ADD VALUE IF NOT EXISTS 'FE_DESKTOP'")
        except sa.exc.DBAPIError:  # pragma: no cover - 对 < PG 9.6 的防御
            op.execute("ALTER TYPE target_kind ADD VALUE 'FE_DESKTOP'")


def downgrade() -> None:
    # PostgreSQL 无法在不做数据迁移的情况下从枚举类型里删除值
    # 那种破坏性操作（重建类型 + 丢弃/重指派所有引用它的行）。桌面
    # 步骤除应用层枚举之外不需要任何 schema 回滚 —— 保持该
    # 类型原样，使既有的 FE_DESKTOP 行永不成孤儿。
    pass
