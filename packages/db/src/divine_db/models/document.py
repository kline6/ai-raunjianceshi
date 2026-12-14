"""Document + DocumentChunk 模型（docs/DATA_MODEL.md §3.10）。

pgvector 的 ``embedding`` 列已在迁移 0045 中删除 —— 它服务的 RAG-to-LLM
设计已被 agent 优先的流程取代（IDE 编码 agent
直接读取仓库/PRD 上下文；见 ROADMAP）。chunk 仍保留用于 FTS/词法检索。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column
from divine_shared.domain.enums import DocumentKind

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.types import PortableJSON


class Document(Base, TimestampMixin):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[DocumentKind] = mapped_column(
        SAEnum(DocumentKind, name="document_kind"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(1024), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON)

    __table_args__ = (Index("ix_documents_workspace_kind", "workspace_id", "kind"),)


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    metadata_json: Mapped[dict[str, Any] | None] = mapped_column("metadata", PortableJSON)

    __table_args__ = (Index("ix_document_chunks_document_id", "document_id"),)
