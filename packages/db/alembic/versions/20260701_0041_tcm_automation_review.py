"""test_cases：自动化复核状态门禁。

阶段 2b（确定性翻译 + 复核门禁）。加入：
  * ``automation_status`` —— ``automation_code`` 的复核状态。NULL = 无
    自动化；``draft`` = 已翻译/生成，等待人工复核；
    ``approved`` = 人工复核并钉住了代码。确定性执行器
    仅在它为 ``approved`` 时执行自动化。
  * ``automation_reviewed_at`` / ``automation_reviewed_by`` —— 审计指针，
    记录谁在何时批准了钉住的代码。

所有列都可空；无需回填（既有用例在
跑完一轮翻译/批准之前为 NULL）。

Revision ID: 0041_tcm_automation_review
Revises: 0040_tcm_automation_lastrun
Create Date: 2026-07-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0041_tcm_automation_review"
down_revision: str | None = "0040_tcm_automation_lastrun"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("test_cases", sa.Column("automation_status", sa.String(length=16), nullable=True))
    op.add_column(
        "test_cases",
        sa.Column("automation_reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "test_cases",
        sa.Column("automation_reviewed_by", sa.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_test_cases_automation_reviewed_by_users",
        "test_cases",
        "users",
        ["automation_reviewed_by"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_test_cases_automation_reviewed_by_users", "test_cases", type_="foreignkey"
    )
    op.drop_column("test_cases", "automation_reviewed_by")
    op.drop_column("test_cases", "automation_reviewed_at")
    op.drop_column("test_cases", "automation_status")
