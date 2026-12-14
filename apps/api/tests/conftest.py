"""api 测试集的共享 fixture。

两种类型：

* ``client`` — 一个生命周期绑定的 ASGI 客户端，不包含数据库（用于从不接触数据库的 capability / health / auth 合同测试）。
* ``api_db`` — 一个带有 Alembic 链在会话期间应用一次的 Postgres（pgvector）测试容器，生成一个 :class:`~api_harness.ApiDb`，其 ``app_for`` / ``client`` 辅助函数重写了 ``get_async_session`` + ``current_active_user``，以便可以端到端地驱动 Task 7 的读取端点与真实数据库。fixture 类位于 ``api_harness``（不在这里），这样测试可以导入它以获取类型提示，而不会在 mypy 的路径上发生 ``conftest`` 模块名冲突。
"""

from __future__ import annotations

import asyncio
import base64
import os
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

# 在测试中默认禁用 OpenTelemetry 导出器 —— 否则，BatchSpanProcessor 将会启动一个后台线程尝试向 localhost:4318 冲刺
# （没有 CI 收集器）。个别可观测性测试可以在构造应用之前通过清除此环境变量来重新启用。
# 使 ``api_harness``（此目录）在 --import-mode=importlib 下可导入，这不会将测试目录添加到 sys.path。在下面导入之前完成。
# """api 测试集的共享 fixtures。 两种风味： * ``client`` — 一个生命周期绑定的 ASGI 客户端，没有数据库（用于从不接触数据库的能力 / 健康 / 认证契约测试）。* * ``api_db`` — 一个应用了 Alembic 链的 Postgres（pgvector）测试容器，每次会话应用一次，生成一个 :class:`~api_harness.ApiDb`，其 ``app_for`` / ``client`` 辅助方法覆盖了 ``get_async_session`` + ``current_active_user``，以便可以端到端地驱动 Task 7 读取端点，针对一个真实的数据库。该工具类位于 ``api_harness``（不是这里）中，以便测试可以导入它进行类型提示，而不会在 mypy 的路径上发生 ``conftest`` 模块名冲突。 """
os.environ.setdefault("DIVINE_OTEL_DISABLED", "true")

# 使 `api_harness`（此目录）在 --import-mode=importlib 下可导入，这不会将测试目录添加到 sys.path。在下面的导入之前完成。
# 这不会将测试目录添加到 sys.path。在下面的导入之前完成。
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
import pytest_asyncio
from api_harness import ApiDb
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from divine_api.main import create_app

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DB_PKG_ROOT = _REPO_ROOT / "packages" / "db"


def _require_docker() -> None:
    """跳过没有可用Docker守护进程时的testcontainers Postgres路径。

    ``DIVINE_DATABASE_URL``（无Docker本地运行文档）完全跳过Docker；否则，为DB后端端点/迁移测试启动一个testcontainer。如果两者都不可能，则明确跳过，而不是在本地ForgeGuard门禁失败——CI运行相同的测试，带有Docker服务。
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


@pytest.fixture(autouse=True)
def _disable_app_bootstrap(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """保持 API 应用测试在 fixture 管理的 DB 会话中进行，并且默认值为零。

    开发者的 `.env` 文件在实际应用启动时启用首次安装的超级管理员初始化。端点测试在 pytest-asyncio 的函数作用域循环下创建多个生命周期绑定的应用；这些应用使用全局生产会话生成器会在循环之间泄露 asyncpg 连接。

    （此处不会剥离 LLM/嵌入式环境：部署基础始终为零，并且提供者通过 Web UI 在工作区中配置，因此该环境是无效的。）
    """
    monkeypatch.setenv("DIVINE_SUPERADMIN_EMAIL", "")
    monkeypatch.setenv("DIVINE_SUPERADMIN_PASSWORD", "")
    yield


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """返回一个通过生命周期绑定到ASGI应用的httpx AsyncClient。"""
    app = create_app()
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


@pytest.fixture(scope="session")
def _database_url() -> Iterator[str]:
    """提供一个应用了Alembic链的pgvector Postgres URL。

    两种模式：

    * 如果设置了``DIVINE_DATABASE_URL``，则针对外部、预先配置的数据库运行测试（无需Docker）。将其指向一个专用的弃用数据库——``api_db`` fixture每次测试前都会清空所有表，因此它绝不能包含真实数据。
    * 否则，启动一个弃用的``pgvector/pgvector:pg16`` testcontainer。
    """
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    if not os.environ.get("DIVINE_ENCRYPTION_KEY"):
        os.environ["DIVINE_ENCRYPTION_KEY"] = base64.urlsafe_b64encode(b"\x00" * 32).decode()

    def _migrate(url: str) -> None:
        prev = os.environ.get("DIVINE_DATABASE_URL")
        os.environ["DIVINE_DATABASE_URL"] = url
        try:
            cfg = Config(str(_DB_PKG_ROOT / "alembic.ini"))
            cfg.set_main_option("script_location", str(_DB_PKG_ROOT / "alembic"))
            cfg.set_main_option("sqlalchemy.url", url)
            command.upgrade(cfg, "head")
        finally:
            if prev is None:
                os.environ.pop("DIVINE_DATABASE_URL", None)
            else:
                os.environ["DIVINE_DATABASE_URL"] = prev

    external = os.environ.get("DIVINE_DATABASE_URL")
    if external:

        async def _bootstrap_external() -> None:
            engine = create_async_engine(external, future=True)
            async with engine.begin() as conn:
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await engine.dispose()

        asyncio.run(_bootstrap_external())
        _migrate(external)
        yield external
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
        _migrate(url)
        yield url


@pytest_asyncio.fixture
async def api_db(_database_url: str) -> AsyncIterator[ApiDb]:
    """返回一个绑定到容器的 :class:`ApiDb`，使用新的engine。

    测试开始前清空所有表（除了Alembic版本记录），因此每次测试都从空数据库开始——测试容器+模式在整个会话中重用，但每次测试的数据隔离，这使得全局唯一的列如``test_cases.public_id``在测试之间不会发生冲突。
    """
    from sqlalchemy import NullPool, text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from divine_db.base import Base

    engine = create_async_engine(_database_url, future=True, poolclass=NullPool)
    table_names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {table_names} RESTART IDENTITY CASCADE"))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield ApiDb(maker=maker)
    finally:
        await engine.dispose()
