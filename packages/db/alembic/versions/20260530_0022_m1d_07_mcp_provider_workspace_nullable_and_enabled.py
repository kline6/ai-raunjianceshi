"""m1d 07 mcp_providers.workspace_id 可空 + mcp_providers.enabled

Revision ID: 0022_m1d_07_mcp_ws_enabled
Revises: 0021_m1d_06_defect_dedup
Create Date: 2026-05-30 00:00:07.000000

内置播种落地之前对 ``mcp_providers`` 的最后一次结构变更：

* 把 ``workspace_id`` 放宽为可空，使内置 / 全局服务商（jirac-mcp、
  github-mcp 等）无需强制一个哨兵工作区即可注册。
* 加入 ``enabled BOOLEAN NOT NULL DEFAULT 'true'``，使我们能以内置
  服务商处于 ``enabled=false`` 状态交付 —— 它们只在首次
  集成连接时激活（M1d-19）。

降级注意（行内亦有说明）：回滚它要求播种迁移（_08）已经降级，
从而不存在 ``workspace_id IS NULL`` 的行 —— 线性链会自动
处理这一点。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0022_m1d_07_mcp_ws_enabled"
down_revision: str | None = "0021_m1d_06_defect_dedup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "mcp_providers",
        "workspace_id",
        existing_type=sa.String(length=32),
        nullable=True,
    )
    op.add_column(
        "mcp_providers",
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("'true'"),
        ),
    )


def downgrade() -> None:
    op.drop_column("mcp_providers", "enabled")
    op.alter_column(
        "mcp_providers",
        "workspace_id",
        existing_type=sa.String(length=32),
        nullable=False,
    )
