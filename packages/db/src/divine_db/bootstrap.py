"""本地模式（SQLite）的建表 —— 直接来自模型，不走 Alembic。

`create_all` 只会添加缺失的*表*，所以早先版本创建的数据库会保留旧列，
任何引用新列的查询都会以 ``no such column`` 失败 —— 发布说明里没说
这件事，而仪表盘给出 500。本地模式现在也会补上模型新增的
列。

ponytail：仅做增量。被删除、改名或改类型的列仍然需要真正的
迁移；这里覆盖的是本地模式实际会遇到的情形，即
一次发布新增了一个可空或带默认值的列。
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import inspect, text
from sqlalchemy.schema import CreateColumn

import divine_db.models  # noqa: F401  # side-effect: register every model on Base.metadata
from divine_db.base import Base

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection
    from sqlalchemy.ext.asyncio import AsyncEngine


async def create_local_schema(engine: AsyncEngine) -> None:
    """创建本地 schema，并补上模型新增的任何列。"""
    async with engine.begin() as conn:
        if conn.dialect.name == "sqlite":
            # sqlite3 legacy transaction mode does not begin on DDL or SELECT.
            # Lock before discovery, including other simultaneous app startups.
            def lock_schema(sync: Connection) -> None:
                if not sync.connection.driver_connection.in_transaction:
                    sync.exec_driver_sql("BEGIN IMMEDIATE")

            await conn.run_sync(lock_schema)
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)
        await conn.run_sync(_drop_legacy_columns)
        if conn.dialect.name == "sqlite":
            await conn.run_sync(_align_sqlite_user_ids)


def _compact_user_id(value: object) -> str:
    """Accept only standard text UUIDs, not arbitrary values with dashes removed."""
    if isinstance(value, str):
        try:
            uid = UUID(value)
        except ValueError:
            pass
        else:
            if value.lower() in (str(uid), uid.hex):
                return uid.hex
    raise RuntimeError("Invalid local user UUID; no identities were changed")


def _align_sqlite_user_ids(conn: Connection) -> None:
    """FastAPI-Users used dashed IDs while SQLAlchemy's SQLite UUID FKs used hex.

    Read the actual database schema, not just today's ORM. Check every key before
    updating any table. Never infer an account by name or merge duplicate rows.
    """
    owners: set[str] = set()
    change_users = False
    for raw in conn.exec_driver_sql("SELECT id FROM users").scalars():
        key = _compact_user_id(raw)
        if key in owners:
            raise RuntimeError("Ambiguous local user UUID; no identities were changed")
        owners.add(key)
        change_users |= key != raw

    refs = conn.exec_driver_sql(
        "SELECT DISTINCT t.name, fk.[from] FROM sqlite_master AS t "
        "JOIN pragma_foreign_key_list(t.name) AS fk "
        "WHERE t.type='table' AND lower(fk.[table])='users' "
        "AND (fk.[to] IS NULL OR lower(fk.[to])='id')"
    ).all()
    quote = conn.dialect.identifier_preparer.quote_identifier
    changes: list[tuple[str, str]] = []
    for table, column in refs:
        name, field = quote(table), quote(column)
        values = conn.exec_driver_sql(
            f"SELECT DISTINCT {field} COLLATE BINARY FROM {name} WHERE {field} IS NOT NULL"
        ).scalars()
        changed = False
        for raw in values:
            key = _compact_user_id(raw)
            if key not in owners:
                raise RuntimeError(f"Unmatched user reference in {table}.{column}")
            changed |= key != raw
        if changed:
            changes.append((name, field))

    # Children first, so even a legacy ON UPDATE action cannot detach a relationship.
    if change_users:
        changes.append(("users", "id"))
    if not changes:
        return
    conn.exec_driver_sql("PRAGMA defer_foreign_keys=ON")
    for name, field in changes:
        normalized = f"lower(replace({field}, '-', ''))"
        before = conn.exec_driver_sql(f"SELECT count(*) FROM {name}").scalar_one()
        conn.exec_driver_sql(
            f"UPDATE {name} SET {field}={normalized} WHERE {field} COLLATE BINARY != {normalized}"
        )
        if conn.exec_driver_sql(f"SELECT count(*) FROM {name}").scalar_one() != before:
            raise RuntimeError(f"Unexpected row count change in {name}")
    if conn.exec_driver_sql(
        "SELECT 1 FROM pragma_foreign_key_check WHERE lower(parent)='users' LIMIT 1"
    ).first():
        raise RuntimeError("Unresolved user foreign key after local UUID conversion")


def _add_missing_columns(conn: Connection) -> None:
    """为数据库缺少的模型列生成 ``ALTER TABLE ... ADD COLUMN``。

    列定义由 SQLAlchemy 自己的 `CreateColumn` 渲染，所以带服务端默认值的
    NOT NULL 列会与模型声明完全一致地到位。*没有*默认值的 NOT NULL 列
    无法加到已有行的表上，所以它会被跳过而不是让
    启动崩溃：添加这类列属于真正的迁移。
    """
    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())
    # 不用 `sorted_tables`：这里 ALTER 顺序无关，而且排序还会
    # 白白为 projects/suites 的 FK 环报警。
    for table in Base.metadata.tables.values():
        if table.name not in existing_tables:
            continue
        present = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in present:
                continue
            if not column.nullable and column.server_default is None:
                continue
            spec = CreateColumn(column).compile(dialect=conn.dialect)
            conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {spec}"))


def _drop_column_and_index(
    conn: Connection,
    table_name: str,
    column_name: str,
    index_name: str | None = None,
) -> None:
    """若存在，安全地从 SQLite 表中删除某列及其可选索引。"""
    import contextlib

    inspector = inspect(conn)
    if table_name not in set(inspector.get_table_names()):
        return
    existing_cols = {c["name"] for c in inspector.get_columns(table_name)}
    if column_name not in existing_cols:
        return
    if index_name:
        with contextlib.suppress(Exception):
            conn.execute(text(f"DROP INDEX IF EXISTS {index_name}"))
    with contextlib.suppress(Exception):
        conn.execute(text(f"ALTER TABLE {table_name} DROP COLUMN {column_name}"))


def _drop_legacy_columns(conn: Connection) -> None:
    """删除新版本中已移除的历史列与索引。

    SQLite 3.35.0+ 支持 ``ALTER TABLE ... DROP COLUMN``。在没有 Alembic
    的本地模式下，这保证升级后的数据库不会残留已废弃的
    NOT NULL 列（例如 0051 里移除的历史能力层级），
    否则新模型生成的 INSERT 语句会被它们搞坏。
    """
    _drop_column_and_index(conn, "runs", "tier_at_runtime", "ix_runs_tier")
    _drop_column_and_index(conn, "workspace_capabilities", "tier", "ix_workspace_capabilities_tier")
    _drop_column_and_index(conn, "workspaces", "strict_zero_validation")
    _drop_column_and_index(conn, "document_chunks", "embedding")


def _main() -> None:
    """CLI：在 ``DIVINE_DATABASE_URL`` 上创建本地 schema。幂等。"""
    import asyncio
    import os

    from sqlalchemy.ext.asyncio import create_async_engine

    url = os.environ.get("DIVINE_DATABASE_URL")
    if not url:
        raise SystemExit("DIVINE_DATABASE_URL is not set")

    async def _run() -> None:
        engine = create_async_engine(url)
        try:
            await create_local_schema(engine)
        finally:
            await engine.dispose()

    asyncio.run(_run())


if __name__ == "__main__":
    _main()
