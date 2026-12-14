"""端到端：迁移（经 conftest testcontainer）→ 插入 Workspace → 查回。"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.workspace import Workspace


@pytest.mark.asyncio
async def test_workspace_insert_and_query(session: AsyncSession) -> None:
    """插入工作区、flush、查回、断言字段。"""
    ws = Workspace(slug="test-engine-roundtrip", name="Engine Roundtrip")
    session.add(ws)
    await session.flush()

    stmt = select(Workspace).where(Workspace.slug == "test-engine-roundtrip")
    result = await session.execute(stmt)
    fetched = result.scalar_one()

    assert fetched.id is not None
    assert len(fetched.id) == 24  # cuid2 长度
    assert fetched.name == "Engine Roundtrip"
    assert fetched.region == "ap-southeast-1"
    assert fetched.created_at is not None
