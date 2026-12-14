"""m1d 05 mcp_providers 的 pin 列：command_pin / image_pin / version_pin / git_ref

Revision ID: 0020_m1d_05_mcp_pins
Revises: 0019_m1d_04_gating_suite
Create Date: 2026-05-30 00:00:05.000000

加入 ``MCP_PLUGINS §13`` 要求的四个出处 / 版本 pin 列。
全部可空；解析器按当前生效的传输方式填充相应的那个：

* ``stdio`` —— ``command_pin``（例如 ``"jirac-mcp@jira-mcp-v2.0.1"``），
  加上可选的 ``git_ref``，供经 git 的 stdio 传输使用（commit SHA 或 tag）。
* docker / image —— ``image_pin``（例如 ``"ghcr.io/divine/postgres-mcp:0.7.1"``）。
* SSE / WS —— ``version_pin``，取自握手的
  ``serverInfo.version``。

长度与 ``packages/db/src/divine_db/models/mcp_provider.py`` 里的
ORM 声明一致。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0020_m1d_05_mcp_pins"
down_revision: str | None = "0019_m1d_04_gating_suite"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "mcp_providers",
        sa.Column("command_pin", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "mcp_providers",
        sa.Column("image_pin", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "mcp_providers",
        sa.Column("version_pin", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "mcp_providers",
        sa.Column("git_ref", sa.String(length=100), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("mcp_providers", "git_ref")
    op.drop_column("mcp_providers", "version_pin")
    op.drop_column("mcp_providers", "image_pin")
    op.drop_column("mcp_providers", "command_pin")
