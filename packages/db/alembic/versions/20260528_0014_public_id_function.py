"""新增 generate_public_id 函数

Revision ID: 0014_public_id_function
Revises: 0013_capability_tables
Create Date: 2026-05-28 00:00:00.000000

按（工作区, 前缀）的序列支撑的公开 ID。plpgsql 函数
``generate_public_id(prefix TEXT, workspace_id TEXT)`` 在首次调用时惰性创建
``pubid_<workspace>_<prefix>`` 序列（START 1000），并返回
``prefix || '-' || nextval`` —— 例如某工作区的前两个测试用例得到
``TC-1000``、``TC-1001``，而在另一个工作区同一前缀又从 ``TC-1000``
开始（独立序列）。

函数体照 docs/DATA_MODEL.md §8 原文。各实体的 ``before_insert``
事件监听器（见 ``divine_db.public_id``）通过
``conn.execute(text("SELECT generate_public_id(:p, :w)"))`` 调用该函数。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "0014_public_id_function"
down_revision: str | None = "0013_capability_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# 函数体见 docs/DATA_MODEL.md §8。``nextval`` 调用里对
# ``quote_ident(seq_name)`` 的包裹为大写前缀（TC / REQ / SUIT）保留大小写 ——
# 没有它，Postgres 在解析 ``nextval`` 的 regclass 时会把未加引号的
# 标识符折叠为小写，于是查找会漏掉 ``CREATE SEQUENCE %I``
# 创建的那个序列（它确实保留大小写）。可见行为
# 与 §8 一致：按（工作区, 前缀）从 1000 起的序列，返回
# ``prefix || '-' || nextval``。
_CREATE_FN = """
CREATE OR REPLACE FUNCTION generate_public_id(prefix TEXT, workspace_id TEXT)
RETURNS TEXT AS $$
DECLARE
  seq_name TEXT := 'pubid_' || replace(workspace_id, '-', '_') || '_' || prefix;
  next_val BIGINT;
BEGIN
  EXECUTE format('CREATE SEQUENCE IF NOT EXISTS %I START 1000', seq_name);
  EXECUTE format('SELECT nextval(%L)', quote_ident(seq_name)) INTO next_val;
  RETURN prefix || '-' || next_val;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.execute(_CREATE_FN)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS generate_public_id(TEXT, TEXT)")
