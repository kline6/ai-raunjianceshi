"""内置 ``postgres-mcp`` 服务商集成测试（M1c Task 8）。

每会话启动一次真实的 Postgres testcontainer，并经通用的
:func:`divine_mcp.client.open_session` 客户端驱动内置进程内
服务器 —— 演练 runner 会走的同一条代码路径，包括
内存流传输、SDK ``ClientSession`` 握手，以及
``psycopg`` 连接池。

SQL 注入测试的存在，是为了让参数化的保证
真正承重：一旦有人把 :class:`psycopg.sql.Identifier` 换成
``f"..."`` 格式串，敌意的列名 / 值就会执行 ``DROP
TABLE``，断言会大声失败。

"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator, Iterator

import psycopg
import pytest
import pytest_asyncio
from divine_mcp.bundled.postgres import (
    PROVIDER_KIND,
    PROVIDER_NAME,
    close_all_pools,
)
from divine_mcp.client import McpSession, open_session
from divine_mcp.errors import McpToolFailed
from divine_mcp.models import McpProviderConfig, McpTransport

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# fixture
# ---------------------------------------------------------------------------


def _require_docker() -> None:
    """Docker 守护进程不可用时跳过 testcontainers 路径。

    这些集成测试需要真实 Postgres。设置了 ``DIVINE_DATABASE_URL``
    时它们跑外部 DB（不用 Docker）；否则启动
    testcontainer。两者都不可能时，明确跳过，而不是让本地
    ForgeGuard 测试门禁失败 —— CI 会用 Docker 服务跑同一批测试。

    """
    import shutil
    import subprocess

    if os.environ.get("DIVINE_DATABASE_URL"):
        return
    if not shutil.which("docker"):
        pytest.skip(
            "docker unavailable; set DIVINE_DATABASE_URL to run against an external Postgres"
        )
    try:
        subprocess.run(["docker", "info"], check=True, capture_output=True, timeout=15)
    except Exception:
        pytest.skip(
            "docker daemon not reachable; set DIVINE_DATABASE_URL to run against an external Postgres"
        )


@pytest.fixture(scope="session")
def postgres_dsn() -> Iterator[str]:
    """产出供 psycopg 使用的隔离 libpq DSN。

    无 Docker 的开发 / 测试运行使用 ``DIVINE_DATABASE_URL``，并在该
    服务器上建一个临时库。变量缺省时，回退到
    原来的 Postgres 16 testcontainer 路径。

    """
    external = os.environ.get("DIVINE_DATABASE_URL")
    if external:
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url

        base_url = make_url(external)
        db_name = f"divine_mcp_pg_{uuid.uuid4().hex}"
        admin_url = base_url.set(drivername="postgresql+psycopg", database="postgres")
        dsn_url = base_url.set(drivername="postgresql", database=db_name)
        admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
        try:
            with admin_engine.connect() as conn:
                conn.execute(text(f'CREATE DATABASE "{db_name}"'))
            yield dsn_url.render_as_string(hide_password=False)
        finally:
            with admin_engine.connect() as conn:
                conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) "
                        "FROM pg_stat_activity WHERE datname = :db_name"
                    ),
                    {"db_name": db_name},
                )
                conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
            admin_engine.dispose()
        return

    _require_docker()

    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("pgvector/pgvector:pg16") as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(5432)
        dsn = (
            f"postgresql://{container.username}:{container.password}"
            f"@{host}:{port}/{container.dbname}"
        )
        yield dsn


@pytest.fixture
def schema(postgres_dsn: str) -> Iterator[None]:
    """每个测试前后重置 ``widgets`` 表以保持隔离。"""
    with psycopg.connect(postgres_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(
            "CREATE TABLE IF NOT EXISTS widgets ("
            "id SERIAL PRIMARY KEY, name TEXT NOT NULL, qty INTEGER NOT NULL)"
        )
        cur.execute("TRUNCATE widgets RESTART IDENTITY")
    yield
    with psycopg.connect(postgres_dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE widgets RESTART IDENTITY")


def _make_provider(dsn: str) -> McpProviderConfig:
    return McpProviderConfig(
        id=f"prov-postgres-{uuid.uuid4()}",
        workspace_id="ws-test",
        name=PROVIDER_NAME,
        kind=PROVIDER_KIND,
        transport=McpTransport.IN_PROCESS,
        endpoint="",
        config_json={"dsn": dsn},
        max_sessions=2,
        spawn_timeout_seconds=10.0,
        call_timeout_seconds=10.0,
    )


@pytest_asyncio.fixture
async def session(postgres_dsn: str) -> AsyncIterator[McpSession]:
    sess = await open_session(_make_provider(postgres_dsn))
    try:
        yield sess
    finally:
        await sess.cleanup()


@pytest_asyncio.fixture(autouse=True)
async def _pool_teardown() -> AsyncIterator[None]:
    """每个测试结束后关闭本模块打开的每个池。"""
    yield
    await close_all_pools()


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------


async def test_spec_metadata() -> None:
    """规格元数据是注册表 / 文档所依据的契约。"""
    assert PROVIDER_NAME == "postgres-mcp"
    assert PROVIDER_KIND == "postgres-mcp"


async def test_lists_six_tools(session: McpSession, schema: None) -> None:
    tools = await session.list_tools()
    names = {t["name"] for t in tools}
    assert names == {
        "db.query",
        "db.exec",
        "db.insert",
        "db.delete",
        "db.assert_row_exists",
        "db.assert_row_count",
    }


async def test_query_select_one(session: McpSession, schema: None) -> None:
    result = await session.call_tool("db.query", {"sql": "SELECT 1 AS n"}, timeout_seconds=10.0)
    rows = json.loads(result.stdout)
    assert rows == [{"n": 1}]


async def test_insert_then_query_roundtrip(session: McpSession, schema: None) -> None:
    insert = await session.call_tool(
        "db.insert",
        {"table": "widgets", "row": {"name": "wrench", "qty": 3}},
        timeout_seconds=10.0,
    )
    assert json.loads(insert.stdout) == {"affected": 1}

    rows_result = await session.call_tool(
        "db.query",
        {"sql": "SELECT name, qty FROM widgets ORDER BY id"},
        timeout_seconds=10.0,
    )
    assert json.loads(rows_result.stdout) == [{"name": "wrench", "qty": 3}]


async def test_assert_row_exists_pass_and_fail(session: McpSession, schema: None) -> None:
    await session.call_tool(
        "db.insert",
        {"table": "widgets", "row": {"name": "hammer", "qty": 1}},
        timeout_seconds=10.0,
    )

    ok = await session.call_tool(
        "db.assert_row_exists",
        {"table": "widgets", "where": {"name": "hammer"}},
        timeout_seconds=10.0,
    )
    assert json.loads(ok.stdout)["ok"] is True

    with pytest.raises(McpToolFailed):
        await session.call_tool(
            "db.assert_row_exists",
            {"table": "widgets", "where": {"name": "missing-tool"}},
            timeout_seconds=10.0,
        )


async def test_assert_row_count_exact_match_and_mismatch(session: McpSession, schema: None) -> None:
    for qty in (1, 2, 3):
        await session.call_tool(
            "db.insert",
            {"table": "widgets", "row": {"name": "nut", "qty": qty}},
            timeout_seconds=10.0,
        )

    ok = await session.call_tool(
        "db.assert_row_count",
        {"table": "widgets", "where": {"name": "nut"}, "count": 3},
        timeout_seconds=10.0,
    )
    assert json.loads(ok.stdout) == {"ok": True, "count": 3}

    with pytest.raises(McpToolFailed):
        await session.call_tool(
            "db.assert_row_count",
            {"table": "widgets", "where": {"name": "nut"}, "count": 99},
            timeout_seconds=10.0,
        )


async def test_delete_removes_row(session: McpSession, schema: None) -> None:
    await session.call_tool(
        "db.insert",
        {"table": "widgets", "row": {"name": "screw", "qty": 7}},
        timeout_seconds=10.0,
    )
    delete = await session.call_tool(
        "db.delete",
        {"table": "widgets", "where": {"name": "screw"}},
        timeout_seconds=10.0,
    )
    assert json.loads(delete.stdout) == {"affected": 1}

    rows_result = await session.call_tool(
        "db.query",
        {"sql": "SELECT COUNT(*) AS n FROM widgets"},
        timeout_seconds=10.0,
    )
    assert json.loads(rows_result.stdout) == [{"n": 0}]


async def test_sql_injection_payload_is_parameterized(
    session: McpSession, schema: None, postgres_dsn: str
) -> None:
    """敌意的 WHERE 值不得把表删掉。"""
    # 造一行数据，好在注入尝试之后验证它仍然存在。
    await session.call_tool(
        "db.insert",
        {"table": "widgets", "row": {"name": "canary", "qty": 1}},
        timeout_seconds=10.0,
    )
    hostile = "'; DROP TABLE widgets; --"

    # 注入风格的值被放进参数槽位，于是查询只是一个
    # 平淡的 "name = $1" 且无匹配。它不得抛错，表在之后
    # 也必须仍然存在。
    result = await session.call_tool(
        "db.delete",
        {"table": "widgets", "where": {"name": hostile}},
        timeout_seconds=10.0,
    )
    assert json.loads(result.stdout) == {"affected": 0}

    # 而 assert_row_exists/count 工具也必须把该载荷当成数据。
    with pytest.raises(McpToolFailed):
        await session.call_tool(
            "db.assert_row_exists",
            {"table": "widgets", "where": {"name": hostile}},
            timeout_seconds=10.0,
        )

    # 旁路核对：表还在，金丝雀行也活着。
    with psycopg.connect(postgres_dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT name FROM widgets WHERE name = %s", ("canary",))
        rows = cur.fetchall()
    assert rows == [("canary",)]
