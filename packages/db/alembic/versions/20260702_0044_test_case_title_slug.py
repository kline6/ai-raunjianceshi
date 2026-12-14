"""test_cases：把展示用 ``title`` 与技术用 ``slug`` 拆开。

``name`` 历史上装着发布方发来的任何东西 —— 对 MCP/生命周期
用例而言那是一个 snake_case 函数 slug（``successful_login_opens_the_dashboard``），
于是它泄漏进了 Cases 与 Runs UI。本迁移引入
正确的数据模型（docs/DATA_MODEL.md §3.4）：

- ``title``  —— 人类可读的展示标题，NOT NULL。从 ``name`` 回填：
  slug 形状的名字在 SQL 里人性化为句首大写；本来就是人话的名字
  原样复制。
- ``slug``   —— 技术键（自动化函数名、发布匹配键）。
  仅当名字确实是 slug 形状时才用 ``name`` 回填。

``name`` 保留为向后兼容字段（以及发布幂等键），
但不再是展示字段。

Revision ID: 0044_test_case_title_slug
Revises: 0043_api_key_encrypted
Create Date: 2026-07-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0044_test_case_title_slug"
down_revision: str | None = "0043_api_key_encrypted"
branch_labels: str | None = None
depends_on: str | None = None

# 在 SQL 里把 slug 人性化为句首大写：分隔符 → 空格，压缩
# 空白、去首尾、首字母大写。（缩写大写是应用层对新行
# 才做的锦上添花；回填这里保持简单。）
_HUMANIZED = (
    "upper(left(trim(regexp_replace(translate(name, '_-', '  '), '\\s+', ' ', 'g')), 1))"
    " || substr(trim(regexp_replace(translate(name, '_-', '  '), '\\s+', ' ', 'g')), 2)"
)


def upgrade() -> None:
    op.add_column("test_cases", sa.Column("title", sa.String(length=255), nullable=True))
    op.add_column("test_cases", sa.Column("slug", sa.String(length=255), nullable=True))

    # slug 形状的名字 = 含 '_' 或 '-'，且无空白。
    op.execute("UPDATE test_cases SET slug = name WHERE name !~ '\\s' AND name ~ '[_-]'")
    op.execute(
        f"UPDATE test_cases SET title = CASE WHEN slug IS NOT NULL THEN {_HUMANIZED} ELSE name END"
    )

    op.alter_column("test_cases", "title", nullable=False)
    op.create_index("ix_test_cases_suite_slug", "test_cases", ["suite_id", "slug"])


def downgrade() -> None:
    op.drop_index("ix_test_cases_suite_slug", table_name="test_cases")
    op.drop_column("test_cases", "slug")
    op.drop_column("test_cases", "title")
