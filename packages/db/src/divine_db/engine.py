"""异步引擎 + session 工厂。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from divine_db.settings import DbSettings


def make_engine(settings: DbSettings | None = None) -> AsyncEngine:
    """构造一个异步引擎。生命周期由调用方负责（dispose()）。"""
    cfg = settings or DbSettings()
    if cfg.database_url.startswith("sqlite"):
        # 本地模式：不调 PG 连接池参数；外键强制必须按连接开启。
        engine = create_async_engine(cfg.database_url, echo=cfg.echo_sql, future=True)

        @event.listens_for(engine.sync_engine, "connect")
        def _sqlite_fk_on(dbapi_connection: object, _record: object) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine
    return create_async_engine(
        cfg.database_url,
        echo=cfg.echo_sql,
        pool_size=cfg.pool_size,
        max_overflow=cfg.max_overflow,
        pool_pre_ping=True,
        future=True,
    )


def make_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """把 session 工厂绑定到提供的引擎上。"""
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


@asynccontextmanager
async def lifespan_engine(
    settings: DbSettings | None = None,
) -> AsyncIterator[tuple[AsyncEngine, async_sessionmaker[AsyncSession]]]:
    """异步上下文管理器，产出 (engine, session_factory) 并在退出时 dispose。"""
    engine = make_engine(settings)
    try:
        yield engine, make_session_factory(engine)
    finally:
        await engine.dispose()
