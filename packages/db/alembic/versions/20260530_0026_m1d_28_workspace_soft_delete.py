"""m1d 28 workspaces.deleted_at 墓碑，用于 slug 确认式 DELETE

Revision ID: 0026_m1d_28_ws_soft_delete
Revises: 0025_m1d_10_req_soft_delete
Create Date: 2026-05-30 00:00:08.000000

``DELETE /workspaces/:id``（仅 OWNER、需输入 slug 确认）把该工作区标记
``deleted_at = now()``，并排入一个异步 ``workspace_cleanup`` ARQ 任务，
由它拆除 MCP 会话、R2 产物与子行。读取在
``deleted_at IS NOT NULL`` 时短路，因此前端危险区的确认会在后台清理
完成之前，立刻把该工作区从列表 / 详情中隐藏。

部分索引 ``ix_workspaces_active`` 让（非常小的）``deleted_at IS
NULL`` 工作集保持热，从而在积累了一些历史工作区墓碑之后，
``GET /workspaces`` 与成员 join 依然保持 keyset 级别的快。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0026_m1d_28_ws_soft_delete"
down_revision: str | None = "0025_m1d_10_req_soft_delete"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_workspaces_active",
        "workspaces",
        ["id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_workspaces_active", table_name="workspaces")
    op.drop_column("workspaces", "deleted_at")
