"""文档响应 DTO（docs/API.md §3.11）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict
from divine_shared.domain.enums import DocumentKind


class DocumentListItem(BaseModel):
    """``GET /documents`` 的列表行，带计算出的 ``chunk_count``。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    kind: DocumentKind
    source: str
    title: str
    content_hash: str
    chunk_count: int
    indexed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DocumentDetail(DocumentListItem):
    """``GET /documents/:id`` 的详情——M1a 阶段不返回分块正文。"""
