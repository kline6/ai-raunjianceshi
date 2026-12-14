"""WorkspaceCapabilityRepo 测试 —— upsert 先插后改。"""

from __future__ import annotations

import pytest
from factories import make_workspace
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.workspace_capability import WorkspaceCapability
from divine_db.repositories.workspace_capabilities import WorkspaceCapabilityRepo
from divine_shared.domain.enums import AutonomyLevel


@pytest.mark.asyncio
async def test_upsert_inserts_then_updates(session: AsyncSession) -> None:
    repo = WorkspaceCapabilityRepo(session)
    ws = await make_workspace(session)

    first = await repo.upsert(ws.id, AutonomyLevel.MANUAL, {"ai": False})
    first_id = first.id

    second = await repo.upsert(ws.id, AutonomyLevel.ASSIST, {"ai": True})
    assert second.id == first_id  # 同一行，就地更新
    assert second.autonomy_level == AutonomyLevel.ASSIST
    assert second.features_json == {"ai": True}

    count = await session.scalar(
        select(func.count())
        .select_from(WorkspaceCapability)
        .where(WorkspaceCapability.workspace_id == ws.id)
    )
    assert count == 1


@pytest.mark.asyncio
async def test_get(session: AsyncSession) -> None:
    repo = WorkspaceCapabilityRepo(session)
    ws = await make_workspace(session)
    assert await repo.get(ws.id) is None
    await repo.upsert(ws.id, AutonomyLevel.MANUAL, {})
    fetched = await repo.get(ws.id)
    assert fetched is not None
