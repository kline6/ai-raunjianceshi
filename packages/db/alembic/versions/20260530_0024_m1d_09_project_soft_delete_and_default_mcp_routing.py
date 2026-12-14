"""m1d 09 projects.deleted_at + projects.default_mcp_routing + 部分索引

Revision ID: 0024_m1d_09_project_soft_delete
Revises: 0023_m1d_08_seed_bundled_mcp
Create Date: 2026-05-30 00:00:09.000000

M1d-5 所需的项目级变更：

* ``projects.deleted_at`` —— 软删除墓碑，由带 ``confirmCascade=true`` 的
  ``DELETE /projects/:id`` 写入，由
  ``POST /projects/:id/restore`` 清除。列表端点
  默认过滤 ``deleted_at IS NULL``。
* ``projects.default_mcp_routing`` —— 项目级 MCP 覆盖映射
  （解析时按 ``MCP_PLUGINS §4.1`` 优先于工作区覆盖）。
  形状与 ``workspaces.mcp_routing_overrides`` 相同：一个 JSONB 字典，映射
  ``target_kind`` -> ``mcp_provider`` 名称。默认 ``{}``。
* 部分索引 ``ix_projects_workspace_active`` —— 覆盖默认的活跃列表
  查询（``WHERE workspace_id = ? AND deleted_at IS NULL``）。
  30 天硬清理的清扫任务推迟到 M2+。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0024_m1d_09_project_soft_delete"
down_revision: str | None = "0023_m1d_08_seed_bundled_mcp"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "projects",
        sa.Column(
            "default_mcp_routing",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_index(
        "ix_projects_workspace_active",
        "projects",
        ["workspace_id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_projects_workspace_active", table_name="projects")
    op.drop_column("projects", "default_mcp_routing")
    op.drop_column("projects", "deleted_at")
