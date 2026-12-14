"""m1d 08 播种内置 jirac-mcp 与 github-mcp 行（workspace_id NULL，enabled=false）

Revision ID: 0023_m1d_08_seed_bundled_mcp
Revises: 0022_m1d_07_mcp_ws_enabled
Create Date: 2026-05-30 00:00:08.000000

交付 M1d-12 / M1d-14 将要包裹的两个内置 MCP 集成跟踪器
服务商。两行都是 ``workspace_id IS NULL``（全局 / 内置），
并且在某个工作区首次连接该集成之前 ``enabled=false``（M1d-19 通过
``McpProviderRepository.flip_enabled``
翻转该标志）。

``command_pin`` 的值按 plan-05b 的 M1d-12 / M1d-14 验收标准钉在
内置二进制的版本上 —— 这些任务落地时 Dockerfile + 适配器
必须与这些 pin 完全一致。

使用稳定的内置 ID（``mcp_builtin_jirac`` / ``mcp_builtin_github``），
使后续迁移和测试可以引用它们而无需按名称重新查询。
``new_id`` 风格的随机值会让集成测试更易抖动。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0023_m1d_08_seed_bundled_mcp"
down_revision: str | None = "0022_m1d_07_mcp_ws_enabled"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BUNDLED_NAMES = ("jirac-mcp", "github-mcp")

# 稳定的内置 ID（必须 <= 32 字符以适配 String(32)）。
_JIRAC_ID = "mcp_builtin_jirac_0000000000000"  # 32 个字符
_GITHUB_ID = "mcp_builtin_github_000000000000"  # 32 个字符


def upgrade() -> None:
    # 与 _07 之后 schema 相符的快照表定义。我们刻意不在这里
    # 引用 ``Base.metadata``，使该迁移即使 ORM 日后
    # 分叉也仍能运行。
    mcp_providers = sa.table(
        "mcp_providers",
        sa.column("id", sa.String(length=32)),
        sa.column("workspace_id", sa.String(length=32)),
        sa.column("name", sa.String(length=120)),
        sa.column("kind", sa.String(length=64)),
        sa.column("endpoint", sa.String(length=1024)),
        sa.column(
            "transport",
            postgresql.ENUM("stdio", "sse", "ws", name="mcp_transport", create_type=False),
        ),
        sa.column("config_json", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("is_default_for_target", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("health_status", sa.String(length=32)),
        sa.column("command_pin", sa.String(length=200)),
        sa.column("enabled", sa.Boolean()),
    )

    op.bulk_insert(
        mcp_providers,
        [
            {
                "id": _JIRAC_ID,
                "workspace_id": None,
                "name": "jirac-mcp",
                "kind": "issue-tracker",
                "endpoint": "jirac-mcp serve --transport stdio",
                "transport": "stdio",
                "config_json": {},
                "is_default_for_target": {},
                "health_status": "unknown",
                "command_pin": "jirac-mcp@jira-mcp-v2.0.1",
                "enabled": False,
            },
            {
                "id": _GITHUB_ID,
                "workspace_id": None,
                "name": "github-mcp",
                "kind": "issue-tracker",
                "endpoint": "github-mcp-server stdio --toolsets issues",
                "transport": "stdio",
                "config_json": {},
                "is_default_for_target": {},
                "health_status": "unknown",
                "command_pin": "github-mcp-server@v1.1.2",
                "enabled": False,
            },
        ],
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM mcp_providers WHERE workspace_id IS NULL AND name IN :names"
        ).bindparams(sa.bindparam("names", _BUNDLED_NAMES, expanding=True))
    )
