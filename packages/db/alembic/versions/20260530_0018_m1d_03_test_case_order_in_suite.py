"""m1d 03 test_cases.order_in_suite + 复合索引 ix_test_cases_suite_order

Revision ID: 0018_m1d_03_case_order
Revises: 0017_m1d_02_suite_soft_delete
Create Date: 2026-05-30 00:00:03.000000

在 ``test_cases`` 上加入手动排序键，外加一个复合 ``(suite_id,
order_in_suite)`` 索引。它驱动套件拖拽重排 UX（M1d-21/22）以及
确定性执行器的套件执行顺序。默认 0；服务层用 ``created_at`` ASC
打破并列。

注意：单列、自动命名的
``ix_test_cases_order_in_suite``（由 SQLAlchemy 在映射列
设置 ``index=True`` 时发出）**不**在这里创建 —— plan-05b
明确我们只加复合索引。ORM 声明相应省略 ``index=True``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0018_m1d_03_case_order"
down_revision: str | None = "0017_m1d_02_suite_soft_delete"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "test_cases",
        sa.Column(
            "order_in_suite",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.create_index(
        "ix_test_cases_suite_order",
        "test_cases",
        ["suite_id", "order_in_suite"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_test_cases_suite_order", table_name="test_cases")
    op.drop_column("test_cases", "order_in_suite")
