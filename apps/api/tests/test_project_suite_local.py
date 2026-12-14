"""SQLite 本地模式下项目唯一性和测试集软删除的读写契约。"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from api_harness import ApiDb
from divine_db.bootstrap import create_local_schema
from divine_shared.domain.enums import Role
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def local_db() -> AsyncIterator[ApiDb]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        await create_local_schema(engine)
        yield ApiDb(async_sessionmaker(engine, expire_on_commit=False))
    finally:
        await engine.dispose()


async def test_project_slug_conflict_only_maps_the_matching_unique_key(local_db: ApiDb) -> None:
    user = await local_db.seed_user(email="slug@example.com")
    ws = await local_db.member_workspace(user, slug="slug-local", role=Role.OWNER)
    headers = {"X-Workspace-Id": ws.id}
    url = "/api/v1/projects"
    async with local_db.client(user, llm_ready=False) as client:
        body = {"name": "粮食产量", "slug": "grain"}
        assert (await client.post(url, json=body, headers=headers)).status_code == 201
        conflict = await client.post(url, json=body, headers=headers)
        assert conflict.status_code == 409
        error = conflict.json()["detail"]["error"]
        assert error["code"] == "DUPLICATE_PROJECT_SLUG"
        assert error["details"]["slug"] == "grain"
        # 其他唯一约束的错误不得被误报为 slug 争用。
        async with local_db.maker() as session:
            await session.execute(text("CREATE UNIQUE INDEX test_unique_name ON projects (name)"))
            await session.commit()
        with pytest.raises(IntegrityError, match=r"UNIQUE constraint failed: projects\.name"):
            await client.post(url, json={**body, "slug": "grain-2"}, headers=headers)
        assert len((await client.get(url, headers=headers)).json()["items"]) == 1


async def test_suite_detail_matches_list_until_explicit_restore(local_db: ApiDb) -> None:
    user = await local_db.seed_user(email="suite@example.com")
    ws = await local_db.member_workspace(user, slug="suite-local", role=Role.OWNER)
    headers = {"X-Workspace-Id": ws.id}
    async with local_db.client(user, llm_ready=False) as client:
        project = await client.post("/api/v1/projects", json={"name": "Grain"}, headers=headers)
        project_id = project.json()["id"]
        suites = "/api/v1/suites"
        suite = await client.post(
            suites, json={"name": "分季产量", "projectId": project_id}, headers=headers
        )
        url = f"{suites}/{suite.json()['id']}"
        listing = f"{suites}?projectId={project_id}"
        assert (await client.delete(url, headers=headers)).status_code == 204
        assert (await client.get(listing, headers=headers)).json() == []
        assert (await client.get(url, headers=headers)).status_code == 404
        assert (await client.post(f"{url}/restore", headers=headers)).status_code == 204
        assert (await client.get(url, headers=headers)).json()["name"] == "分季产量"
        assert (await client.get(listing, headers=headers)).json()[0]["id"] == suite.json()["id"]
