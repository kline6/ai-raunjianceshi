"""m2 recorder_sessions 表，供实时浏览器录制器使用（M2-2）

Revision ID: 0028_m2_recorder_sessions
Revises: 0027_m1e_auth_invites
Create Date: 2026-06-01 00:00:00.000000

加入 ``recorder_sessions`` 表，支撑实时 Playwright-MCP 浏览器
录制器（M2 Task 4）。``generator_runs`` 与 ``code_exports`` 已在
链中（revision ``0012_audit_logs``），因此本迁移只加
录制器表。

列与 ``packages/db/src/divine_db/models/recorder_session.py`` 一致：

* ``id`` —— cuid2 文本主键（``String(32)``，与 schema 其余部分一致）。
* ``workspace_id`` —— 外键→workspaces，``ON DELETE CASCADE``（租户边界）。
* ``user_id`` —— 可空外键→users（打开该会话的人）。
* ``project_id`` —— 外键→projects（录制的用例落在某个项目的套件下）。
* ``captured_events_json`` —— jsonb 事件日志，默认 ``[]``。
* ``status`` —— ``active`` / ``finalized`` / ``cancelled`` / ``expired``。
* ``expires_at`` —— TTL；部分索引让空闲清扫查询保持便宜。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0028_m2_recorder_sessions"
down_revision: str | None = "0027_m1e_auth_invites"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "recorder_sessions",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("workspace_id", sa.String(length=32), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", sa.String(length=32), nullable=False),
        sa.Column("start_url", sa.Text(), nullable=False),
        sa.Column(
            "mcp_provider",
            sa.String(length=64),
            nullable=False,
            server_default="playwright-mcp",
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="active",
        ),
        sa.Column(
            "captured_events_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("ws_room", sa.String(length=120), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalized_case_id", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["finalized_case_id"], ["test_cases.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_recorder_sessions_workspace_status",
        "recorder_sessions",
        ["workspace_id", "status"],
    )
    op.create_index(
        "ix_recorder_sessions_expires_at",
        "recorder_sessions",
        ["expires_at"],
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade() -> None:
    op.drop_index("ix_recorder_sessions_expires_at", table_name="recorder_sessions")
    op.drop_index("ix_recorder_sessions_workspace_status", table_name="recorder_sessions")
    op.drop_table("recorder_sessions")
