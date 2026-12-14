"""m1d 04 projects.gating_suite_id（外键指向 suites，ON DELETE SET NULL）

Revision ID: 0019_m1d_04_gating_suite
Revises: 0018_m1d_03_case_order
Create Date: 2026-05-30 00:00:04.000000

在每个项目上加入一个可选的固定冒烟套件引用。用于：

* Webhook 触发的门禁执行（M1d-16 / M1d-17 / M1d-18）—— 若项目
  没有门禁套件，webhook 处理器以 422 拒绝。
* Dashboard 的「提升为门禁」自动驾驶动作（M1d-26）。

宽度为 ``String(32)``，与 revision ``0004_projects_suites`` 中声明的
实际 ``suites.id`` 宽度一致。外键用 ``ON DELETE SET NULL``，使删除
底层套件时把项目指针置空，而不是级联删除。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0019_m1d_04_gating_suite"
down_revision: str | None = "0018_m1d_03_case_order"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FK_NAME = "fk_projects_gating_suite_id_suites"


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("gating_suite_id", sa.String(length=32), nullable=True),
    )
    op.create_foreign_key(
        _FK_NAME,
        "projects",
        "suites",
        ["gating_suite_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(_FK_NAME, "projects", type_="foreignkey")
    op.drop_column("projects", "gating_suite_id")
