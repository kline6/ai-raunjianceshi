"""m1d 06 uq_defects_auto_dedup 部分唯一索引

Revision ID: 0021_m1d_06_defect_dedup
Revises: 0020_m1d_05_mcp_pins
Create Date: 2026-05-30 00:00:06.000000

加入 M1d-10 自动缺陷登记器使用的部分唯一索引，按
``(run_id, test_case_id)`` 对系统创建的缺陷去重。谓词
``created_by = 'system'`` 保证人工登记的缺陷在同一 run+case
组合上仍可重复（例如一个 QA 在同一个失败步骤上同时报
UI 缺陷和后端缺陷）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0021_m1d_06_defect_dedup"
down_revision: str | None = "0020_m1d_05_mcp_pins"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_defects_auto_dedup",
        "defects",
        ["run_id", "test_case_id"],
        unique=True,
        postgresql_where=sa.text("created_by = 'system'"),
    )


def downgrade() -> None:
    op.drop_index("uq_defects_auto_dedup", table_name="defects")
