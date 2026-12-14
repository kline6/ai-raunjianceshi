"""在 llm_configs 上存储 OAuth 凭据（Sign in with ChatGPT）。

Revision ID: 0049_llm_config_oauth
Revises: 0048_fe_desktop_target_kind
Create Date: 2026-08-19
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0049_llm_config_oauth"
down_revision: str | None = "0048_fe_desktop_target_kind"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # 既有行都靠粘贴密钥认证，因此给一个服务端默认值。
    op.add_column(
        "llm_configs",
        sa.Column(
            "auth_method",
            sa.String(length=16),
            nullable=False,
            server_default="api_key",
        ),
    )
    # 以 JSON 装着整套 token 的 AES-GCM blob，因此一次刷新只重写一个
    # 列，明文 token 永不到达数据库。
    op.add_column(
        "llm_configs",
        sa.Column("oauth_tokens_encrypted", sa.LargeBinary(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("llm_configs", "oauth_tokens_encrypted")
    op.drop_column("llm_configs", "auth_method")
