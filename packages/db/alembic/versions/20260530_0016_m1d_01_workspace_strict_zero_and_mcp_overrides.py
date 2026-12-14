"""m1d 01 工作区 strict_zero_validation + mcp_routing_overrides 开关

Revision ID: 0016_m1d_01_workspace_flags
Revises: 0015_run_step_logs
Create Date: 2026-05-30 00:00:01.000000

第一个 M1d 迁移。加入手动 TCM 写入路径（M1d-2 起）所需的
两个工作区级开关：

* ``workspaces.strict_zero_validation`` —— 为 true（默认）时，
  ZERO 层级校验器按 ``CAPABILITY_TIERS §6.3`` 拒绝缺少可执行代码的
  测试步骤。翻成 false 后，工作区可以在配置执行器之前
  先落只走手动的用例。
* ``workspaces.mcp_routing_overrides`` —— 按 ``target_kind`` →
  ``mcp_provider_name`` 的工作区级覆盖映射，见 ``MCP_PLUGINS §4.1``。
  解析时合并在套件级覆盖（revision _02 加入）之下。

两列都是新增，带 NOT NULL 默认值，因此既有行自动回填；
downgrade 会把它们删掉。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0016_m1d_01_workspace_flags"
down_revision: str | None = "0015_run_step_logs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "strict_zero_validation",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("'true'"),
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "mcp_routing_overrides",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("workspaces", "mcp_routing_overrides")
    op.drop_column("workspaces", "strict_zero_validation")
