"""test_cases：按工作区的 public_id 唯一性（吃狗粮阻塞项 #3）。

``public_id`` 曾是全局唯一，却按工作区生成（每个工作区
自己发 ``TC-N`` 序列），于是任何第 2+ 个工作区的第一个用例
都撞在 ``TC-1`` 上。本迁移加入 ``test_cases.workspace_id``（从
suite -> project 链回填），并把全局唯一换成复合
``(workspace_id, public_id)``，使每个工作区拥有自己的序列。

Revision ID: 0037_test_cases_ws_public_id
Revises: 0036_m9_plugin_registry
Create Date: 2026-06-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0037_test_cases_ws_public_id"
down_revision: str | None = "0036_m9_plugin_registry"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # 1. 先以可空加列，再从 suite -> project -> workspace 回填。
    op.add_column("test_cases", sa.Column("workspace_id", sa.String(length=32), nullable=True))
    op.execute(
        """
        UPDATE test_cases AS tc
        SET workspace_id = p.workspace_id
        FROM suites AS s
        JOIN projects AS p ON p.id = s.project_id
        WHERE s.id = tc.suite_id
        """
    )
    op.alter_column("test_cases", "workspace_id", nullable=False)
    op.create_foreign_key(
        "fk_test_cases_workspace_id_workspaces",
        "test_cases",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # 2. 把全局唯一换成按工作区的复合唯一。
    op.drop_constraint("uq_test_cases_public_id", "test_cases", type_="unique")
    op.create_unique_constraint(
        "uq_test_cases_workspace_public_id",
        "test_cases",
        ["workspace_id", "public_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_test_cases_workspace_public_id", "test_cases", type_="unique")
    op.create_unique_constraint("uq_test_cases_public_id", "test_cases", ["public_id"])
    op.drop_constraint("fk_test_cases_workspace_id_workspaces", "test_cases", type_="foreignkey")
    op.drop_column("test_cases", "workspace_id")
