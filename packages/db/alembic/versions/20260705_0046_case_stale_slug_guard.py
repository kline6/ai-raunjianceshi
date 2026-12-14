"""test_cases：STALE 状态 + (suite_id, slug) 唯一性守卫。

复测加固（MCP 生命周期）：

- ``case_status`` 枚举新增 ``STALE`` —— 一个此前已发布的 MCP 用例，
  最新一次生成不再产出它（它的场景从应用里消失了）。
  与 DEPRECATED（人工决定）和 ARCHIVED（隐藏）不同。
- 部分唯一索引 ``uq_test_cases_suite_slug``，作用于 (suite_id, slug) 上
  带 slug 的活跃行。批量导入在应用侧已经去重；该
  索引让并发复测产生的重复 TestCase 在数据库层面不可能。
  既有的重复项先消歧（较旧的行获得
  ``-dup-<id>`` slug 后缀以保留历史，最新一行保留原键）。

Revision ID: 0046_case_stale_slug_guard
Revises: 0045_drop_chunk_embedding
Create Date: 2026-07-05
"""

from __future__ import annotations

from alembic import op

revision: str = "0046_case_stale_slug_guard"
down_revision: str | None = "0045_drop_chunk_embedding"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # PG12+ 允许在事务内 ADD VALUE，只要新值
    # 不在同一事务里使用 —— 本迁移从不写 STALE。
    op.execute("ALTER TYPE case_status ADD VALUE IF NOT EXISTS 'STALE'")

    # 为已存在的重复项消歧：每个 (suite_id, slug) 保留最近更新的
    # 那一行，其余加后缀，使数据不丢。
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY suite_id, slug
                       ORDER BY updated_at DESC, id DESC
                   ) AS rn
            FROM test_cases
            WHERE slug IS NOT NULL AND deleted_at IS NULL
        )
        UPDATE test_cases t
        SET slug = t.slug || '-dup-' || t.id
        FROM ranked r
        WHERE t.id = r.id AND r.rn > 1
        """
    )
    op.create_index(
        "uq_test_cases_suite_slug",
        "test_cases",
        ["suite_id", "slug"],
        unique=True,
        postgresql_where="slug IS NOT NULL AND deleted_at IS NULL",
    )


def downgrade() -> None:
    op.drop_index("uq_test_cases_suite_slug", table_name="test_cases")
    # PG 无法就地删除枚举值；把 STALE 留在类型里对旧代码
    # 无害（它只是从不写它）。
