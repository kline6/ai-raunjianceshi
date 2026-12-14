"""允许账户级审计不归属工作区。

Revision ID: 0055_account_audit_scope
Revises: 0054_test_data_and_datasets
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0055_account_audit_scope"
down_revision: str = "0054_test_data_and_datasets"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("audit_logs") as batch:
        batch.alter_column("workspace_id", existing_type=sa.String(32), nullable=True)
    # 旧 SQLite 安装可能未启用外键，保留并修正其中原已存在的改名审计。
    logs = sa.table("audit_logs", sa.column("workspace_id"), sa.column("action"))
    op.execute(
        logs.update()
        .where(logs.c.workspace_id == "", logs.c.action == "user.rename")
        .values(workspace_id=None)
    )


def downgrade() -> None:
    # SQLite 的 batch 模式会重建表。先检查，避免失败时遗留临时表。
    context = op.get_context()
    if context.dialect.name == "sqlite" and not context.as_sql:
        logs = sa.table("audit_logs", sa.column("workspace_id"))
        account_log = (
            sa.select(sa.literal(1)).select_from(logs).where(logs.c.workspace_id.is_(None)).limit(1)
        )
        if op.get_bind().scalar(account_log) is not None:
            raise RuntimeError("Cannot downgrade while account-scoped audit records exist")
    # PostgreSQL 的 NOT NULL 操作会在事务中拒绝降级并保留审计记录。
    with op.batch_alter_table("audit_logs") as batch:
        batch.alter_column("workspace_id", existing_type=sa.String(32), nullable=False)
