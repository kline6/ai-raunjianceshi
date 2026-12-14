"""api_keys：以 AES-GCM 加密存储完整密钥（可回读副本）。

加入 ``key_encrypted``，使管理 UI 能从每一行复制真正的密钥
（产品决策：便利优先于严格的 show-once，对自托管实例可以接受）。
SHA-256 的 ``key_hash`` 仍是认证路径；这一列只被管理员在
列表界面读取。既有的行为 NULL（在本迁移之前创建 —— 无法回读，
只显示其前缀）。

Revision ID: 0043_api_key_encrypted
Revises: 0042_api_keys
Create Date: 2026-07-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0043_api_key_encrypted"
down_revision: str | None = "0042_api_keys"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("api_keys", sa.Column("key_encrypted", sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    op.drop_column("api_keys", "key_encrypted")
