"""共享的 DB 测试 fixture。

一个 session 作用域的 ``pgvector/pgvector:pg16`` testcontainer 每个
测试会话启动一次。先创建 ``vector`` 扩展，再通过
``alembic upgrade head`` 施加完整 Alembic 迁移链（不是
``metadata.create_all`` —— 我们要跑真实的迁移）。每个测试拿一个
函数作用域的 ``AsyncSession``，其工作在 teardown 时回滚，于是
测试保持隔离。

项目级使用 ``--import-mode=importlib``，所以本目录没有
``__init__.py``（以后也不能有）。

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

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import NullPool, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def _require_docker() -> None:
    """没有可用 Docker 守护进程时跳过 testcontainers Postgres 路径。

    这些集成测试需要真实 Postgres。``DIVINE_DATABASE_URL``
    （文档里的无 Docker 本地运行方式）会完全跳过 Docker；否则会
    启动 testcontainer。两者都不可行时，明确 skip，而不是让本地
    ForgeGuard 门禁失败 —— CI 会用 Docker 服务跑同样的测试
    （见 .github/workflows/ci.yml）。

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


_DB_PKG_ROOT = Path(__file__).resolve().parent.parent  # packages/db

# ``--import-mode=importlib`` 不会把 tests 目录放进 ``sys.path``，所以
# 共享的 ``factories`` 模块（本 conftest 的同级）默认不可导入。
# 显式把本目录加进去，于是任何测试子包里 ``from factories import ...``
# 都能用，而不需要 tests/__init__.py。
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)


@pytest.fixture(scope="session", autouse=True)
def _encryption_key() -> Iterator[None]:
    """确保 DIVINE_ENCRYPTION_KEY 已设置，供 EncryptedBytes 往返加解密。"""
    if not os.environ.get("DIVINE_ENCRYPTION_KEY"):
        os.environ["DIVINE_ENCRYPTION_KEY"] = base64.urlsafe_b64encode(b"\x00" * 32).decode()
    yield


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """产出一个指向一次性 Postgres 16（pgvector）数据库的 asyncpg URL。

    若设置了 ``DIVINE_DATABASE_URL``（无 Docker 的本地运行 —— 见项目
    测试说明），则原样使用它，并规整为 asyncpg 驱动。
    否则启动一个 session 作用域的 ``pgvector/pgvector:pg16`` testcontainer。

    ``testcontainers`` 没有类型标注，所以容器对象只保留在局部
    （绝不出现在 fixture 签名里），以满足 ``disallow_any_unimported``。

    """
    explicit = os.environ.get("DIVINE_DATABASE_URL")
    if explicit:
        url = explicit
        if url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        elif url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+asyncpg://", 1)
        yield url
        return
    # 惰性导入：``testcontainers`` 只在 Docker 路径需要，
    # 而提供 ``DIVINE_DATABASE_URL`` 时该路径会被整体跳过。
    _require_docker()

    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(5432)
        url = (
            f"postgresql+asyncpg://{container.username}:{container.password}"
            f"@{host}:{port}/{container.dbname}"
        )
        yield url


async def _create_vector_extension(database_url: str) -> None:
    engine = create_async_engine(database_url, future=True)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    await engine.dispose()


@pytest.fixture(scope="session")
def _migrated(database_url: str) -> Iterator[None]:
    """每个会话创建一次 vector 扩展并施加全部迁移。

    这个 fixture 有意保持**同步**：Alembic 的 ``env.py`` 内部通过
    ``asyncio.run`` 驱动异步引擎，而这是无法嵌套在异步 fixture 的
    事件循环里的。我们在私有循环上跑扩展初始化，再从同步上下文
    调用 ``command.upgrade``。

    ``alembic/env.py`` 从 ``DbSettings``（``DIVINE_DATABASE_URL``）解析数据库
    URL，所以在升级期间我们把该环境变量指向 testcontainer ——
    否则迁移会打到开发/compose 数据库而不是容器里。

    """
    asyncio.run(_create_vector_extension(database_url))

    prev = os.environ.get("DIVINE_DATABASE_URL")
    os.environ["DIVINE_DATABASE_URL"] = database_url
    try:
        cfg = Config(str(_DB_PKG_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(_DB_PKG_ROOT / "alembic"))
        cfg.set_main_option("sqlalchemy.url", database_url)
        command.upgrade(cfg, "head")
    finally:
        if prev is None:
            os.environ.pop("DIVINE_DATABASE_URL", None)
        else:
            os.environ["DIVINE_DATABASE_URL"] = prev
    yield


@pytest_asyncio.fixture
async def engine(database_url: str, _migrated: None) -> AsyncIterator[AsyncEngine]:
    """函数作用域引擎 —— 避免 asyncio 严格模式下跨事件循环复用。"""
    eng = create_async_engine(database_url, future=True, poolclass=NullPool)
    try:
        yield eng
    finally:
        await eng.dispose()


@pytest_asyncio.fixture
async def session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """函数作用域会话；teardown 时回滚以保持隔离。"""
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with factory() as s:
        try:
            yield s
        finally:
            await s.rollback()
