"""document_chunks：删掉未使用的 pgvector ``embedding`` 列。

该列随 0011 一起交付，用于计划中的 RAG-to-LLM 管道
（CAPABILITY_TIERS §5），但没有任何代码路径写入或查询过它 —— 语义
用例搜索（M4-2）按需 embed、不持久化向量。RAG
设计本身已被 agent 优先的流程取代：IDE 编码代理直接读
仓库/PRD 上下文，因此服务端检索不再列入计划。

0001/0011 创建的 ``vector`` 扩展原样保留（幂等，
各处已应用）；把它从链中移除推迟到
SQLite/本地优先那次改造，而那次本来就要重做方言假设。

Revision ID: 0045_drop_chunk_embedding
Revises: 0044_test_case_title_slug
Create Date: 2026-07-04
"""

from __future__ import annotations

from alembic import op

revision: str = "0045_drop_chunk_embedding"
down_revision: str | None = "0044_test_case_title_slug"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE document_chunks DROP COLUMN IF EXISTS embedding")


def downgrade() -> None:
    # 按 0011 创建它时的样子精确恢复可变维列。数据
    # 不可恢复（从没有东西写过它）。
    op.execute("ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS embedding vector")
