"""m1d 02 套件 mcp_routing_overrides + suites.deleted_at + 部分索引

Revision ID: 0017_m1d_02_suite_soft_delete
Revises: 0016_m1d_01_workspace_flags
Create Date: 2026-05-30 00:00:02.000000

M1d-3 / M1d-4 / M1d-21 所需的套件级变更：

* ``suites.mcp_routing_overrides`` —— 套件级 MCP 覆盖映射；解析时
  优先于工作区覆盖（``MCP_PLUGINS §4.1``）。
* ``suites.deleted_at`` —— 软删除墓碑，由带 ``confirmCascade=true``
  的 ``DELETE /suites/:id`` 写入，由 ``POST /suites/:id/restore``
  清除（M1d-4）。列表端点默认过滤
  ``deleted_at IS NULL``。
* 部分索引 ``ix_suites_project_active`` —— 覆盖默认的活跃列表
  查询（``WHERE project_id = ? AND deleted_at IS NULL``）。
  30 天硬清理的清扫任务推迟到 M2+。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0017_m1d_02_suite_soft_delete"
down_revision: str | None = "0016_m1d_01_workspace_flags"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "suites",
        sa.Column(
            "mcp_routing_overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "suites",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_suites_project_active",
        "suites",
        ["project_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_suites_project_active", table_name="suites")
    op.drop_column("suites", "deleted_at")
    op.drop_column("suites", "mcp_routing_overrides")
