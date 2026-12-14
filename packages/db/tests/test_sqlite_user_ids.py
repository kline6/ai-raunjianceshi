"""Native SQLite user identity compatibility, without touching the configured database."""

import uuid

import pytest
import pytest_asyncio
from divine_db.base import Base
from divine_db.bootstrap import create_local_schema
from divine_db.engine import make_engine
from divine_db.models.tenancy import Membership
from divine_db.models.user import User
from divine_db.models.workspace import Workspace
from divine_db.settings import DbSettings
from fastapi_users_db_sqlalchemy.generics import GUID
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import asyncpg
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker


@pytest_asyncio.fixture
async def engine():
    db = make_engine(DbSettings(database_url="sqlite+aiosqlite:///:memory:"))
    try:
        await create_local_schema(db)
        yield db
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_new_local_user_is_a_valid_fk_target(engine):
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        user = User(name="QA", email="qa@example.com", hashed_password="unused")
        space = Workspace(slug="review", name="Review")
        session.add_all([user, space])
        await session.flush()
        session.add(Membership(user_id=user.id, workspace_id=space.id))
    async with sessions() as session:
        assert (await session.scalar(text("PRAGMA foreign_keys"))) == 1
        assert (await session.execute(text("PRAGMA foreign_key_check"))).all() == []
        assert (await session.scalar(text("SELECT length(id) FROM users"))) == 32
        assert isinstance(user.id, uuid.UUID)
        assert (await session.get(User, user.id)).name == "QA"
        assert (await session.scalar(select(User.id).where(User.id == str(user.id)))) == user.id
        assert (await session.scalar(select(User.id).join(Membership))) == user.id


async def _legacy(engine, variant="mixed"):
    # This reproduces the historical API writer, which did not enforce foreign keys.
    a, b = uuid.uuid4(), uuid.uuid4()
    async with engine.connect() as conn:
        await conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        await conn.exec_driver_sql(
            "CREATE TABLE historical_reviews (owner TEXT REFERENCES users(id), note TEXT)"
        )
        await conn.exec_driver_sql(
            "INSERT INTO users (id, name, email, hashed_password, is_active, is_verified, "
            "is_superuser) VALUES (?, 'Staff', ?, 'unused', 1, 1, 0)",
            [
                (str(a), "first@example.com"),
                (a.hex if variant == "collision" else b.hex, "second@example.com"),
            ],
        )
        await conn.exec_driver_sql(
            "INSERT INTO workspaces (id, slug, name, region) VALUES ('w', 'w', 'Review', 'test')"
        )
        await conn.exec_driver_sql(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES (?, 'w', ?, 'QA')",
            [("m1", a.hex), ("m2", str(b))],
        )
        await conn.exec_driver_sql(
            "INSERT INTO historical_reviews VALUES (?, ?)",
            [
                (str(a).upper(), "keep-me"),
                (
                    {"invalid": "not-a-uuid", "orphan": uuid.uuid4().hex}.get(variant, b.hex),
                    "second",
                ),
                (None, "no-owner"),
            ],
        )
        if variant == "fault":
            await conn.exec_driver_sql(
                "CREATE TRIGGER stop_id_update BEFORE UPDATE OF id ON users "
                "BEGIN SELECT RAISE(ABORT, 'fault-injection'); END"
            )
        await conn.commit()
        await conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    return a, b


async def _snapshot(engine):
    async with engine.connect() as conn:
        return [
            (await conn.exec_driver_sql(f"SELECT * FROM {table} ORDER BY rowid")).all()
            for table in ("users", "memberships", "historical_reviews")
        ]


@pytest.mark.asyncio
async def test_mixed_local_ids_are_repaired_without_row_loss_or_rewrites_on_restart(engine):
    a, b = await _legacy(engine)
    before = await _snapshot(engine)
    await create_local_schema(engine)
    after = await _snapshot(engine)
    assert [len(rows) for rows in after] == [len(rows) for rows in before] == [2, 2, 3]
    assert after[2] == [(a.hex, "keep-me"), (b.hex, "second"), (None, "no-owner")]
    async with engine.connect() as conn:
        assert (await conn.exec_driver_sql("PRAGMA foreign_key_check")).all() == []
        assert (await conn.exec_driver_sql("PRAGMA foreign_keys")).scalar_one() == 1
        changes = (await conn.exec_driver_sql("SELECT total_changes()")).scalar_one()
    await create_local_schema(engine)
    async with engine.connect() as conn:
        assert (await conn.exec_driver_sql("SELECT total_changes()")).scalar_one() == changes
    assert (await _snapshot(engine)) == after
    async with async_sessionmaker(engine)() as session:
        found = await session.scalars(select(User.id).join(Membership).where(User.id.in_([a, b])))
        assert set(found) == {a, b}
        assert (await session.get(User, a)).email == "first@example.com"
        assert (await session.get(User, b)).email == "second@example.com"


@pytest.mark.asyncio
@pytest.mark.parametrize("variant", ["collision", "invalid", "orphan", "fault"])
async def test_user_id_repair_fails_closed_and_rolls_back(engine, variant):
    await _legacy(engine, variant)
    before = await _snapshot(engine)
    with pytest.raises(IntegrityError if variant == "fault" else RuntimeError):
        await create_local_schema(engine)
    assert (await _snapshot(engine)) == before


def test_postgres_auth_guid_and_all_user_fks_are_unchanged():
    pg = asyncpg.dialect()
    actual = User.__table__.c.id.type
    original = GUID()
    assert actual.compile(dialect=pg) == original.compile(dialect=pg) == "UUID"
    uid = uuid.uuid4()
    for method in ("bind_processor", "result_processor"):
        args = (pg,) if method == "bind_processor" else (pg, None)
        old = getattr(original.dialect_impl(pg), method)(*args)
        new = getattr(actual.dialect_impl(pg), method)(*args)
        assert new(uid) == old(uid)
    refs = [
        fk
        for t in Base.metadata.tables.values()
        for fk in t.foreign_keys
        if fk.target_fullname == "users.id"
    ]
    assert refs and all(fk.parent.type.compile(dialect=pg) == "UUID" for fk in refs)
