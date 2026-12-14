"""documents + chunks 测试（Task 2i；embedding 列已在 0045 移除）。"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.ids import new_id
from divine_db.models.document import Document, DocumentChunk
from divine_db.models.workspace import Workspace
from divine_shared.domain.enums import DocumentKind


async def _document(session: AsyncSession) -> Document:
    ws = Workspace(slug=f"ws-{new_id()}", name="WS")
    session.add(ws)
    await session.flush()
    doc = Document(
        workspace_id=ws.id,
        kind=DocumentKind.PRD,
        source="file://prd.md",
        title="PRD",
        content_hash="abc123",
    )
    session.add(doc)
    await session.flush()
    return doc


@pytest.mark.asyncio
async def test_document_chunk_roundtrip(session: AsyncSession) -> None:
    doc = await _document(session)
    c0 = DocumentChunk(document_id=doc.id, chunk_index=0, content="a")
    c1 = DocumentChunk(document_id=doc.id, chunk_index=1, content="b")
    session.add_all([c0, c1])
    await session.flush()


@pytest.mark.asyncio
async def test_document_cascade_to_chunks(session: AsyncSession) -> None:
    doc = await _document(session)
    chunk = DocumentChunk(document_id=doc.id, chunk_index=0, content="a")
    session.add(chunk)
    await session.flush()
    cid = chunk.id

    await session.delete(doc)
    await session.flush()
    session.expunge_all()
    assert await session.get(DocumentChunk, cid) is None
