"""M1d-1 Alembic 链的往返 + 架构形状测试。

这些测试为每个 **模块** 启动一个新鲜的 ``pgvector/pgvector:pg16`` 测试容器（我们锻炼的模式切换——列添加、部分唯一索引、带有 SET NULL 的外键——如果重用单个容器，测试之间会泄露状态），然后通过经典的 Alembic 驱动循环：

升级 head → 回滚 <pre-m1d> → 升级 head

并断言每个新列 / 索引 / 种植行的行为符合 plan-05b §M1d-1 接受标准。

为什么使用模块范围的容器而不是会话范围的：往返测试有意回滚整个 M1d 链，然后重新应用它。其余 api 测试套件中的同租户测试假设 ``升级 head`` 只应用了一次且从未被撤销；共享一个容器会导致这种期望出现死锁。

每个测试的隔离：每个断言 fixture 都在其工作区中显式包裹一个异步事务，并在清理时回滚，因此插入的测试可以验证例如 ``mcp_providers.workspace_id IS NULL`` 的语义不会泄露到捆绑的 MCP 验证查询中，而不会影响兄弟测试。
"""

from __future__ import annotations

import asyncio
import base64
import os
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import pytest_asyncio

if TYPE_CHECKING:
    from alembic.config import Config

_REPO_ROOT = Path(__file__).resolve().parents[4]
_DB_PKG_ROOT = _REPO_ROOT / "packages" / "db"

# Last revision *之前*的 M1d 链——往返降级目标。
_PRE_M1D_REV = "0015_run_step_logs"


def _require_docker() -> None:
    """跳过没有可用Docker守护进程时的testcontainers Postgres路径。

    ``DIVINE_DATABASE_URL``（文档中说明的无Docker本地运行）完全跳过Docker；否则这些M1d迁移往返测试会启动一个pgvector测试容器。如果两者都不可能，明确跳过而不是在本地ForgeGuard门禁失败——CI会使用Docker服务运行相同的测试。
    """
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


def _script_head(cfg: Config) -> str:
    """迁移脚本的当前头部——确保新的修订版在M1d链上落地时往返断言仍然有效。"""
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(cfg).get_current_head()
    assert head is not None  # 一个分支的历史会返回 None
    return head


@pytest.fixture(scope="module")
def _m1d_database_url() -> Iterator[str]:
    """为M1d往返测试提供专用的pgvector数据库。"""
    from sqlalchemy import text
    from sqlalchemy.engine import URL as SqlAlchemyUrl
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import create_async_engine

    if not os.environ.get("DIVINE_ENCRYPTION_KEY"):
        os.environ["DIVINE_ENCRYPTION_KEY"] = base64.urlsafe_b64encode(b"\x00" * 32).decode()

    external = os.environ.get("DIVINE_DATABASE_URL")
    if external:
        base_url = make_url(external)
        db_name = f"divine_m1d_{uuid.uuid4().hex}"
        admin_url = base_url.set(drivername="postgresql+psycopg", database="postgres")
        async_url: SqlAlchemyUrl = base_url.set(
            drivername="postgresql+asyncpg",
            database=db_name,
        )

        from sqlalchemy import create_engine

        admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
        try:
            with admin_engine.connect() as conn:
                conn.execute(text(f'CREATE DATABASE "{db_name}"'))

            async def _bootstrap_external() -> None:
                engine = create_async_engine(async_url, future=True)
                async with engine.begin() as conn:
                    await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                await engine.dispose()

            asyncio.run(_bootstrap_external())
            yield async_url.render_as_string(hide_password=False)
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

    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(5432)
        url = (
            f"postgresql+asyncpg://{container.username}:{container.password}"
            f"@{host}:{port}/{container.dbname}"
        )

        async def _bootstrap() -> None:
            engine = create_async_engine(url, future=True)
            async with engine.begin() as conn:
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await engine.dispose()

        asyncio.run(_bootstrap())
        yield url


def _alembic_cfg(url: str) -> Config:
    from alembic.config import Config as _Config

    cfg = _Config(str(_DB_PKG_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_DB_PKG_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


@pytest.fixture(scope="module")
def _migrated_head(_m1d_database_url: str) -> Iterator[str]:
    """每次模块运行时应用完整的Alembic链到头部。"""
    from alembic import command

    prev = os.environ.get("DIVINE_DATABASE_URL")
    os.environ["DIVINE_DATABASE_URL"] = _m1d_database_url
    try:
        command.upgrade(_alembic_cfg(_m1d_database_url), "head")
        yield _m1d_database_url
    finally:
        if prev is None:
            os.environ.pop("DIVINE_DATABASE_URL", None)
        else:
            os.environ["DIVINE_DATABASE_URL"] = prev


@pytest_asyncio.fixture
async def _engine(_migrated_head: str) -> AsyncIterator[object]:
    """函数级的异步引擎，覆盖迁移后的容器。"""
    from sqlalchemy import NullPool
    from sqlalchemy.ext.asyncio import create_async_engine

    eng = create_async_engine(_migrated_head, future=True, poolclass=NullPool)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def _conn(_engine: object) -> AsyncIterator[object]:
    """在一个始终回滚的显式事务中进行异步连接。

    使用``engine.begin()``会在上下文退出时提交，并将每个测试的行泄漏到捆绑的MCP验证查询中（这些查询选择``workspace_id IS NULL``）。显式事务+finally回滚保持共享模式干净，同时仍允许每个测试执行真实的``INSERT``语句。
    """
    conn = await _engine.connect()  # type: ignore[attr-defined]
    trans = await conn.begin()
    try:
        yield conn
    finally:
        await trans.rollback()
        await conn.close()


# ---------------------------------------------------------------------------
# 往返流程：升级 head → 回滚 pre-m1d → 再次升级 head
# ---------------------------------------------------------------------------


def test_upgrade_all_m1d_revisions_round_trips(_m1d_database_url: str) -> None:
    """``alembic upgrade head`` → ``downgrade <pre-m1d>`` → ``upgrade head`` 清洁。"""
    from alembic import command
    from sqlalchemy import create_engine, text

    prev = os.environ.get("DIVINE_DATABASE_URL")
    os.environ["DIVINE_DATABASE_URL"] = _m1d_database_url
    try:
        cfg = _alembic_cfg(_m1d_database_url)
        # 使用同步引擎进行断言扫描（Alembic的命令API是同步的；我们保持一致）。
        command.upgrade(cfg, "head")

        # 回滚流程：回滚所有8个M1d版本修订，然后重新应用它们。
        # 降级后，捆绑的种子必须不存在，且`enabled`列不应存在于mcp_providers表中。
        sync_url = _m1d_database_url.replace("+asyncpg", "+psycopg")

        # 重新应用M1d。
        command.downgrade(cfg, _PRE_M1D_REV)

        # 降级后，捆绑的种子必须不存在，并且 ``enabled`` 列
        # 模式断言（在模块作用域的升级主版本之后运行）。
        eng = create_engine(sync_url, future=True)
        try:
            with eng.connect() as c:
                rev = c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                assert rev == _PRE_M1D_REV
                seeds = c.execute(
                    text(
                        "SELECT COUNT(*) FROM mcp_providers "
                        "WHERE name IN ('jirac-mcp', 'github-mcp')"
                    )
                ).scalar_one()
                assert seeds == 0
                col = c.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name='mcp_providers' AND column_name='enabled'"
                    )
                ).first()
                assert col is None
        finally:
            eng.dispose()

        # 每个测试都使用`_conn` fixture，该fixture总是回滚，因此测试插入的数据不会泄漏到升级后的验证查询中。
        command.upgrade(cfg, "head")

        eng = create_engine(sync_url, future=True)
        try:
            with eng.connect() as c:
                rev = c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                assert rev == _script_head(cfg)
                seeds = c.execute(
                    text(
                        "SELECT COUNT(*) FROM mcp_providers "
                        "WHERE name IN ('jirac-mcp', 'github-mcp')"
                    )
                ).scalar_one()
                assert seeds == 2
        finally:
            eng.dispose()
    finally:
        if prev is None:
            os.environ.pop("DIVINE_DATABASE_URL", None)
        else:
            os.environ["DIVINE_DATABASE_URL"] = prev


# ---------------------------------------------------------------------------
# 模块作用域升级头部之后的模式结构断言。
# 每个测试都使用了 ``_conn`` 固定项，始终会回滚，因此测试
# 插入操作不会泄漏到升级后的验证查询中。
# ---------------------------------------------------------------------------


def _new_id() -> str:
    return uuid.uuid4().hex


async def _make_workspace(conn: object) -> str:
    """插入一个最小的工作区并返回其id。"""
    from sqlalchemy import text

    wsid = _new_id()
    await conn.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO workspaces (id, slug, name, region) VALUES (:id, :s, :n, 'ap-southeast-1')"
        ),
        {"id": wsid, "s": f"ws-{wsid[:8]}", "n": "T"},
    )
    return wsid


async def _make_suite(conn: object, wsid: str) -> tuple[str, str]:
    """为给定的工作区插入一个项目+套件并返回(pid, sid)。"""
    from sqlalchemy import text

    pid = _new_id()
    await conn.execute(  # type: ignore[attr-defined]
        text("INSERT INTO projects (id, workspace_id, slug, name) VALUES (:id, :ws, :slug, :name)"),
        {"id": pid, "ws": wsid, "slug": f"p-{pid[:6]}", "name": "P"},
    )
    sid = _new_id()
    await conn.execute(  # type: ignore[attr-defined]
        text('INSERT INTO suites (id, project_id, name, "order") VALUES (:id, :p, :n, 0)'),
        {"id": sid, "p": pid, "n": "S"},
    )
    return pid, sid


@pytest.mark.asyncio
async def test_removed_workspace_validation_column_is_absent(_conn: object) -> None:
    from sqlalchemy import text

    result = await _conn.execute(  # type: ignore[attr-defined]
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'workspaces' AND column_name = 'strict_zero_validation'"
        )
    )
    assert result.scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_workspaces_mcp_routing_overrides_defaults_empty_object(_conn: object) -> None:
    from sqlalchemy import text

    wsid = await _make_workspace(_conn)
    val = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT mcp_routing_overrides FROM workspaces WHERE id = :id"),
        {"id": wsid},
    )
    assert val.scalar_one() == {}


@pytest.mark.asyncio
async def test_suites_deleted_at_partial_index_exists(_conn: object) -> None:
    """升级后存在部分索引``ix_suites_project_active``。"""
    from sqlalchemy import text

    row = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT indexname FROM pg_indexes WHERE indexname = 'ix_suites_project_active'")
    )
    assert row.scalar_one() == "ix_suites_project_active"
    # 定义包括部分谓词。
    defn = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT indexdef FROM pg_indexes WHERE indexname='ix_suites_project_active'")
    )
    assert "deleted_at IS NULL" in defn.scalar_one()


@pytest.mark.asyncio
async def test_test_cases_order_in_suite_defaults_zero(_conn: object) -> None:
    from sqlalchemy import text

    wsid = await _make_workspace(_conn)
    _, sid = await _make_suite(_conn, wsid)
    cid = _new_id()
    await _conn.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO test_cases (id, suite_id, workspace_id, public_id, name, title, source, status, priority) "
            "VALUES (:id, :s, :ws, :pub, :n, :n, 'MANUAL', 'ACTIVE', 'P2')"
        ),
        {"id": cid, "s": sid, "ws": wsid, "pub": f"TC-{cid[:6]}", "n": "C"},
    )
    order = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT order_in_suite FROM test_cases WHERE id = :id"), {"id": cid}
    )
    assert order.scalar_one() == 0


@pytest.mark.asyncio
async def test_test_cases_suite_order_composite_index_exists(_conn: object) -> None:
    from sqlalchemy import text

    row = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT indexname FROM pg_indexes WHERE indexname = 'ix_test_cases_suite_order'")
    )
    assert row.scalar_one() == "ix_test_cases_suite_order"


@pytest.mark.asyncio
async def test_projects_gating_suite_id_fk_on_delete_set_null(_conn: object) -> None:
    """删除门禁套件会将``projects.gating_suite_id``置空。"""
    from sqlalchemy import text

    wsid = await _make_workspace(_conn)
    pid, sid = await _make_suite(_conn, wsid)
    await _conn.execute(  # type: ignore[attr-defined]
        text("UPDATE projects SET gating_suite_id = :s WHERE id = :p"),
        {"s": sid, "p": pid},
    )
    await _conn.execute(  # type: ignore[attr-defined]
        text("DELETE FROM suites WHERE id = :s"), {"s": sid}
    )
    val = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT gating_suite_id FROM projects WHERE id = :p"), {"p": pid}
    )
    assert val.scalar_one() is None


@pytest.mark.asyncio
async def test_mcp_provider_pins_all_nullable(_conn: object) -> None:
    """插入一个所有四个pin列都为NULL的提供商不应抛出异常。"""
    from sqlalchemy import text

    wsid = await _make_workspace(_conn)
    mid = _new_id()
    await _conn.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO mcp_providers ("
            "  id, workspace_id, name, kind, endpoint, transport,"
            "  config_json, is_default_for_target, health_status"
            ") VALUES ("
            "  :id, :ws, :n, 'playwright', 'stdio://x', 'stdio',"
            "  '{}'::jsonb, '{}'::jsonb, 'unknown'"
            ")"
        ),
        {"id": mid, "ws": wsid, "n": f"px-{mid[:6]}"},
    )
    pins = await _conn.execute(  # type: ignore[attr-defined]
        text(
            "SELECT command_pin, image_pin, version_pin, git_ref FROM mcp_providers WHERE id = :id"
        ),
        {"id": mid},
    )
    assert pins.one() == (None, None, None, None)


@pytest.mark.asyncio
async def test_defects_auto_dedup_partial_unique_scoped_to_system(_engine: object) -> None:
    """uq_defects_auto_dedup 块处理重复的系统缺陷；用户提交的重复项通过。

    该测试不能使用回滚的 ``_conn`` fixture，因为我们需要在第二次插入时观察到 ``IntegrityError`` —— 部分唯一索引仅在同一次事务中同时可见两行时才会触发。我们使用专用的工作区 + 执行 + 用例范围，并在结束时清理。
    """
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    conn = await _engine.connect()  # type: ignore[attr-defined]
    trans = await conn.begin()
    try:
        wsid = await _make_workspace(conn)
        pid, sid = await _make_suite(conn, wsid)
        cid = _new_id()
        await conn.execute(
            text(
                "INSERT INTO test_cases (id, suite_id, workspace_id, public_id, name, title, source, status, priority) "
                "VALUES (:id, :s, :ws, :pub, :n, :n, 'MANUAL', 'ACTIVE', 'P2')"
            ),
            {"id": cid, "s": sid, "ws": wsid, "pub": f"TC-{cid[:6]}", "n": "C"},
        )
        rid = _new_id()
        await conn.execute(
            text(
                "INSERT INTO runs ("
                "  id, public_id, workspace_id, project_id, name, env, trigger, status,"
                "  total_steps, passed_steps, failed_steps"
                ") VALUES ("
                "  :id, :pub, :ws, :p, 'r', 'test', 'MANUAL', 'FAIL',"
                "  1, 0, 1"
                ")"
            ),
            {"id": rid, "pub": f"RUN-{rid[:6]}", "ws": wsid, "p": pid},
        )

        # 第一个系统缺陷——成功。
        await conn.execute(
            text(
                "INSERT INTO defects ("
                "  id, public_id, workspace_id, test_case_id, run_id,"
                "  title, severity, status, agent_diagnosis_kind, created_by"
                ") VALUES ("
                "  :id, :pub, :ws, :tc, :run, 'T', 'MEDIUM', 'OPEN',"
                "  'MANUAL_TRIAGE', 'system'"
                ")"
            ),
            {
                "id": _new_id(),
                "pub": f"SUIT-{_new_id()[:6]}",
                "ws": wsid,
                "tc": cid,
                "run": rid,
            },
        )

        # 第二个相同（运行，用例）的系统缺陷——部分唯一索引拒绝。
        with pytest.raises(IntegrityError):
            await conn.execute(
                text(
                    "INSERT INTO defects ("
                    "  id, public_id, workspace_id, test_case_id, run_id,"
                    "  title, severity, status, agent_diagnosis_kind, created_by"
                    ") VALUES ("
                    "  :id, :pub, :ws, :tc, :run, 'T2', 'MEDIUM', 'OPEN',"
                    "  'MANUAL_TRIAGE', 'system'"
                    ")"
                ),
                {
                    "id": _new_id(),
                    "pub": f"SUIT-{_new_id()[:6]}",
                    "ws": wsid,
                    "tc": cid,
                    "run": rid,
                },
            )

        # 该插入操作中止了事务；为用户提交的重试开始一个新的事务。
        # 用户字段重试。
        await trans.rollback()
        trans = await conn.begin()

        wsid = await _make_workspace(conn)
        pid, sid = await _make_suite(conn, wsid)
        cid = _new_id()
        await conn.execute(
            text(
                "INSERT INTO test_cases (id, suite_id, workspace_id, public_id, name, title, source, status, priority) "
                "VALUES (:id, :s, :ws, :pub, :n, :n, 'MANUAL', 'ACTIVE', 'P2')"
            ),
            {"id": cid, "s": sid, "ws": wsid, "pub": f"TC-{cid[:6]}", "n": "C"},
        )
        rid = _new_id()
        await conn.execute(
            text(
                "INSERT INTO runs ("
                "  id, public_id, workspace_id, project_id, name, env, trigger, status,"
                "  total_steps, passed_steps, failed_steps"
                ") VALUES ("
                "  :id, :pub, :ws, :p, 'r', 'test', 'MANUAL', 'FAIL',"
                "  1, 0, 1"
                ")"
            ),
            {"id": rid, "pub": f"RUN-{rid[:6]}", "ws": wsid, "p": pid},
        )
        # 用户提交的缺陷——相同的（运行，用例）不适用部分谓词。
        await conn.execute(
            text(
                "INSERT INTO defects ("
                "  id, public_id, workspace_id, test_case_id, run_id,"
                "  title, severity, status, agent_diagnosis_kind, created_by"
                ") VALUES ("
                "  :id, :pub, :ws, :tc, :run, 'U1', 'MEDIUM', 'OPEN',"
                "  'MANUAL_TRIAGE', 'user_u1'"
                ")"
            ),
            {
                "id": _new_id(),
                "pub": f"SUIT-{_new_id()[:6]}",
                "ws": wsid,
                "tc": cid,
                "run": rid,
            },
        )
        await conn.execute(
            text(
                "INSERT INTO defects ("
                "  id, public_id, workspace_id, test_case_id, run_id,"
                "  title, severity, status, agent_diagnosis_kind, created_by"
                ") VALUES ("
                "  :id, :pub, :ws, :tc, :run, 'U2', 'MEDIUM', 'OPEN',"
                "  'MANUAL_TRIAGE', 'user_u2'"
                ")"
            ),
            {
                "id": _new_id(),
                "pub": f"SUIT-{_new_id()[:6]}",
                "ws": wsid,
                "tc": cid,
                "run": rid,
            },
        )
    finally:
        await trans.rollback()
        await conn.close()


@pytest.mark.asyncio
async def test_mcp_providers_workspace_id_nullable_post_m1d(_conn: object) -> None:
    """必须插入的打包提供者行（``workspace_id IS NULL``）。"""
    from sqlalchemy import text

    mid = _new_id()
    await _conn.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO mcp_providers ("
            "  id, workspace_id, name, kind, endpoint, transport,"
            "  config_json, is_default_for_target, health_status"
            ") VALUES ("
            "  :id, NULL, :n, 'custom', 'stdio://x', 'stdio',"
            "  '{}'::jsonb, '{}'::jsonb, 'unknown'"
            ")"
        ),
        {"id": mid, "n": f"bundle-{mid[:6]}"},
    )
    val = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT workspace_id FROM mcp_providers WHERE id = :id"), {"id": mid}
    )
    assert val.scalar_one() is None


@pytest.mark.asyncio
async def test_mcp_providers_enabled_defaults_true_post_m1d(_conn: object) -> None:
    from sqlalchemy import text

    wsid = await _make_workspace(_conn)
    mid = _new_id()
    await _conn.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO mcp_providers ("
            "  id, workspace_id, name, kind, endpoint, transport,"
            "  config_json, is_default_for_target, health_status"
            ") VALUES ("
            "  :id, :ws, :n, 'playwright', 'stdio://x', 'stdio',"
            "  '{}'::jsonb, '{}'::jsonb, 'unknown'"
            ")"
        ),
        {"id": mid, "ws": wsid, "n": f"px-{mid[:6]}"},
    )
    val = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT enabled FROM mcp_providers WHERE id = :id"), {"id": mid}
    )
    assert val.scalar_one() is True


@pytest.mark.asyncio
async def test_seeded_jirac_mcp_row_disabled(_conn: object) -> None:
    from sqlalchemy import text

    row = await _conn.execute(  # type: ignore[attr-defined]
        text(
            "SELECT enabled, command_pin, workspace_id FROM mcp_providers WHERE name = 'jirac-mcp'"
        )
    )
    assert row.one() == (False, "jirac-mcp@jira-mcp-v2.0.1", None)


@pytest.mark.asyncio
async def test_seeded_github_mcp_row_disabled(_conn: object) -> None:
    from sqlalchemy import text

    row = await _conn.execute(  # type: ignore[attr-defined]
        text(
            "SELECT enabled, command_pin, workspace_id FROM mcp_providers WHERE name = 'github-mcp'"
        )
    )
    assert row.one() == (False, "github-mcp-server@v1.1.2", None)


@pytest.mark.asyncio
async def test_bundled_mcp_providers_post_upgrade_query(_conn: object) -> None:
    """计划-05b § M1d-1 验证：此部分超出范围，没有新的全局公共-id 序列。"""
    from sqlalchemy import text

    rows = await _conn.execute(  # type: ignore[attr-defined]
        text(
            "SELECT name, enabled, workspace_id FROM mcp_providers "
            "WHERE workspace_id IS NULL ORDER BY name"
        )
    )
    assert rows.all() == [
        ("github-mcp", False, None),
        ("jirac-mcp", False, None),
    ]


@pytest.mark.asyncio
async def test_no_new_global_public_id_sequences(_conn: object) -> None:
    """计划-05b § M1d-1 验证：此部分超出范围，NOW()谓词索引被禁止。"""
    from sqlalchemy import text

    rows = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT relname FROM pg_class WHERE relkind='S' AND relname LIKE 'pubid_%global%'")
    )
    assert rows.all() == []


@pytest.mark.asyncio
async def test_no_ix_runs_dedup_recent_index(_conn: object) -> None:
    """端到端测试套件，针对 api 包（M1d-29）。单个测试模块（:mod:`test_auto_defect_e2e`）驱动从 runner → categorizer → DefectAutoFiler → 外部问题 + Slack 任务链，针对测试容器 Postgres + Alembic 头部。标记为 ``@pytest.mark.e2e``，因此它不会出现在默认的 ``pytest -m "not e2e"`` 选择器中；CI 需要明确选择 ``m1d-e2e`` 作业（参见 ``.github/workflows/ci.yml``）。此测试套件不导出任何内容 —— 不是一个模块。测试直接从 :mod:`test_auto_defect_e2e` 导入。"""
    from sqlalchemy import text

    rows = await _conn.execute(  # type: ignore[attr-defined]
        text("SELECT indexname FROM pg_indexes WHERE indexname='ix_runs_dedup_recent'")
    )
    assert rows.all() == []
