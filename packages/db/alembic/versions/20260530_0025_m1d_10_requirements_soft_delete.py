"""m1d 09 requirements.deleted_at + 部分活跃索引

Revision ID: 0024_m1d_09_req_soft_delete
Revises: 0023_m1d_08_seed_bundled_mcp
Create Date: 2026-05-30 00:00:09.000000

M1d-6（需求 + 链接 CRUD）所需的需求级变更：

* ``requirements.deleted_at`` —— 软删除墓碑，由
  ``DELETE /requirements/:id`` 设置，由 ``POST /requirements/:id/restore`` 清除。
  列表 / GET 端点默认过滤 ``deleted_at IS NULL``；墓碑
  仍留在数据库里，使审计与恢复可用。
* 部分索引 ``ix_requirements_project_active`` —— 覆盖默认的
  活跃列表查询（``WHERE project_id = ? AND deleted_at IS NULL``）。硬
  清理的清扫任务推迟到 M2+。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0025_m1d_10_req_soft_delete"
down_revision: str | None = "0024_m1d_09_project_soft_delete"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "requirements",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_requirements_project_active",
        "requirements",
        ["project_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_requirements_deleted_at",
        "requirements",
        ["deleted_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_requirements_deleted_at", table_name="requirements")
    op.drop_index("ix_requirements_project_active", table_name="requirements")
    op.drop_column("requirements", "deleted_at")
