"""文档读取端点（docs/API.md §3.11）——工作区作用域、分页。

文档直接携带 ``workspace_id``。每行暴露一个计算出的
``chunk_count``（列表场景用一条分组查询批量取）；M1a 不返回
分块正文。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.document import Document
from divine_db.repositories.documents import DocumentRepo
from divine_shared.domain.enums import DocumentKind
from divine_shared.schemas.pagination import Page, PageMeta

from divine_api.auth.db import get_async_session
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.routers._pagination import decode_cursor_or_400, encode_next
from divine_api.schemas.document import DocumentDetail, DocumentListItem

router = APIRouter(prefix="/api/v1", tags=["documents"])


def _list_item(row: Document, chunk_count: int) -> DocumentListItem:
    return DocumentListItem(
        id=row.id,
        workspace_id=row.workspace_id,
        kind=row.kind,
        source=row.source,
        title=row.title,
        content_hash=row.content_hash,
        chunk_count=chunk_count,
        indexed_at=row.indexed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("/documents", response_model=Page[DocumentListItem])
async def list_documents(
    kind: DocumentKind | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> Page[DocumentListItem]:
    """列出工作区已索引的文档（可按类型过滤），分页。"""
    repo = DocumentRepo(session)
    decoded = decode_cursor_or_400(cursor)
    rows, next_keyset = await repo.list_by_workspace(
        ctx.workspace_id, kind=kind, cursor=decoded, limit=limit
    )
    counts = await repo.chunk_counts([r.id for r in rows])
    return Page[DocumentListItem](
        items=[_list_item(r, counts.get(r.id, 0)) for r in rows],
        meta=PageMeta(next_cursor=encode_next(next_keyset), limit=limit),
    )


@router.get("/documents/{document_id}", response_model=DocumentDetail)
async def get_document(
    document_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> DocumentDetail:
    """返回单个文档及其 chunk_count；跨工作区时 404。"""
    repo = DocumentRepo(session)
    row = await repo.get_by_id(document_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="document not found")
    counts = await repo.chunk_counts([row.id])
    base = _list_item(row, counts.get(row.id, 0))
    return DocumentDetail(**base.model_dump())
