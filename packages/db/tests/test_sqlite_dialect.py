"""双方言：schema 与类型必须在 SQLite（本地模式）与 PG 上都可用。"""

from pathlib import Path

import pytest
from sqlalchemy import Column, MetaData, String, Table, insert, select
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.mark.asyncio
async def test_portable_json_roundtrip_sqlite(tmp_path: Path) -> None:
    from divine_db.types import PortableJSON

    metadata = MetaData()
    t = Table(
        "json_probe",
        metadata,
        Column("id", String(32), primary_key=True),
        Column("payload", PortableJSON),
    )
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'probe.db'}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
        await conn.execute(insert(t).values(id="x1", payload={"a": [1, 2], "b": {"c": True}}))
        row = (await conn.execute(select(t.c.payload).where(t.c.id == "x1"))).scalar_one()
    await engine.dispose()
    assert row == {"a": [1, 2], "b": {"c": True}}


@pytest.mark.asyncio
async def test_make_engine_sqlite_enforces_foreign_keys(tmp_path: Path) -> None:
    from sqlalchemy import text
    from divine_db.engine import make_engine
    from divine_db.settings import DbSettings

    settings = DbSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'fk.db'}")
    engine = make_engine(settings)
    async with engine.connect() as conn:
        fk = (await conn.execute(text("PRAGMA foreign_keys"))).scalar_one()
    await engine.dispose()
    assert fk == 1


@pytest.mark.asyncio
async def test_create_local_schema_builds_full_schema(tmp_path: Path) -> None:
    from sqlalchemy import inspect
    from divine_db.bootstrap import create_local_schema
    from divine_db.engine import make_engine
    from divine_db.settings import DbSettings

    settings = DbSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'schema.db'}")
    engine = make_engine(settings)
    await create_local_schema(engine)

    async with engine.connect() as conn:
        tables = await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names())
    await engine.dispose()

    # 核心生命周期表 —— 若它们存在，说明 create_all 端到端成功
    for expected in ("runs", "run_steps", "artifacts"):
        assert expected in tables, f"table {expected} missing; leftover PG-only DDL?"


@pytest.mark.asyncio
async def test_heatmap_cells_on_sqlite(tmp_path: Path) -> None:
    """本地模式：``heatmap_cells`` 必须按 (day, hour) 分桶，且不使用仅 PG 的 SQL。

    这是分析热力图 500 的回归 —— LOCAL/ZERO SQLite 后端上的
    ``sqlite3.OperationalError: no such function: date_trunc``。查询现在
    在 Python 里分桶，于是与引擎无关。

    """
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.ext.asyncio import async_sessionmaker
    from divine_db.bootstrap import create_local_schema
    from divine_db.engine import make_engine
    from divine_db.ids import new_id
    from divine_db.models.project import Project
    from divine_db.models.run import Run
    from divine_db.models.workspace import Workspace
    from divine_db.repositories.runs import RunRepo
    from divine_db.settings import DbSettings
    from divine_shared.domain.enums import RunStatus, RunTrigger

    settings = DbSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'hm.db'}")
    engine = make_engine(settings)
    await create_local_schema(engine)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        ws = Workspace(slug=f"ws-{new_id()}", name="WS")
        session.add(ws)
        await session.flush()
        project = Project(workspace_id=ws.id, slug=f"p-{new_id()}", name="P")
        session.add(project)
        await session.flush()

        base = datetime(2026, 7, 9, 21, 30, tzinfo=UTC)
        # 同一天同一小时两次执行，另一次在次日不同小时
        for created in (base, base + timedelta(minutes=5), base + timedelta(days=1, hours=2)):
            session.add(
                Run(
                    public_id=f"R-{new_id()}",
                    project_id=project.id,
                    name="Run",
                    trigger=RunTrigger.MANUAL,
                    status=RunStatus.PASS,
                    created_at=created,
                )
            )
        await session.flush()

        cells = await RunRepo(session).heatmap_cells(project.id, base - timedelta(days=2))
    await engine.dispose()

    counts = {(day.date().isoformat(), hour): count for day, hour, count in cells}
    assert counts == {("2026-07-09", 21): 2, ("2026-07-10", 23): 1}


@pytest.mark.asyncio
async def test_public_id_generated_on_sqlite(tmp_path: Path) -> None:
    """本地模式：before_insert 监听器不得依赖 PG 的 plpgsql 函数。

    这是本地 bundle 发布 500 的回归 —— 首次插入用例时的
    ``sqlite3.OperationalError: no such function: generate_public_id``。

    """
    from factories import make_project, make_suite, make_workspace
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from divine_db.bootstrap import create_local_schema
    from divine_db.engine import make_engine
    from divine_db.models.case import TestCase
    from divine_db.public_id import generate_public_id, set_workspace_id
    from divine_db.settings import DbSettings
    from divine_shared.domain.enums import CaseSource

    settings = DbSettings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'pubid.db'}")
    engine = make_engine(settings)
    await create_local_schema(engine)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        ws = await make_workspace(session)
        project = await make_project(session, workspace=ws)
        suite = await make_suite(session, project=project)

        pids = []
        for i in range(2):
            case = TestCase(
                suite_id=suite.id, workspace_id=ws.id, name=f"case-{i}", source=CaseSource.MANUAL
            )
            set_workspace_id(case, ws.id)
            session.add(case)
            await session.flush()
            pids.append(case.public_id)
        assert pids == ["TC-1000", "TC-1001"]

        # 异步服务层包装函数走同样的 SQLite 分支
        assert await generate_public_id(session, "R", ws.id) == "R-1000"
        await session.commit()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_local_schema_adds_columns_a_release_grew(tmp_path: Path) -> None:
    """早先版本创建的数据库会保留它的表，于是 `create_all`
    会跳过它们，之后新增的任何列都仍然缺失 —— 这表现为
    `no such column` 500，而不是用户能处理的任何提示。"""
    import sqlalchemy as sa
    from sqlalchemy.ext.asyncio import create_async_engine
    from divine_db.bootstrap import create_local_schema

    url = f"sqlite+aiosqlite:///{tmp_path / 'old.db'}"
    engine = create_async_engine(url)
    try:
        await create_local_schema(engine)
        async with engine.begin() as conn:
            await conn.execute(sa.text("ALTER TABLE llm_configs DROP COLUMN auth_method"))

        await create_local_schema(engine)

        async with engine.begin() as conn:
            rows = await conn.execute(sa.text("PRAGMA table_info(llm_configs)"))
            columns = {row[1] for row in rows}
        assert "auth_method" in columns
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_utc_datetime_roundtrip_sqlite(tmp_path: Path) -> None:
    """Issue #176：UtcDateTime 在 SQLite 上必须保留时区信息与 UTC。"""
    from datetime import UTC, datetime

    from divine_db.types import UtcDateTime

    metadata = MetaData()
    t = Table(
        "dt_probe",
        metadata,
        Column("id", String(32), primary_key=True),
        Column("created_at", UtcDateTime),
    )
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'dt_probe.db'}", future=True)
    dt_input = datetime(2026, 9, 10, 10, 0, 0, tzinfo=UTC)
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
        await conn.execute(insert(t).values(id="x1", created_at=dt_input))
        row = (await conn.execute(select(t.c.created_at).where(t.c.id == "x1"))).scalar_one()
    await engine.dispose()

    assert row is not None
    assert row.tzinfo is not None
    assert row.tzinfo == UTC
    assert row == dt_input
