"""Alembic env —— 感知异步，URL 取自 DbSettings。"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig
from typing import TYPE_CHECKING

import divine_db.models  # noqa: F401  -- 副作用导入，用于填充模型注册表
from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config
from divine_db.base import Base
from divine_db.settings import DbSettings

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection

config = context.config

if config.config_file_name is not None:
    # disable_existing_loggers=False 保留应用 logger（例如
    # ``divine_api.integrations.registry``），使 pytest 的 ``caplog`` 仍能
    # 在迁移测试触发 env.py 加载之后捕获它们的记录。
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# 从 DbSettings（环境驱动）取 URL，注入 alembic 的 config 字典。
_settings = DbSettings()
config.set_main_option("sqlalchemy.url", _settings.database_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """以 'offline' 模式运行迁移（不连数据库）。"""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """同步迁移执行器 —— Alembic 的 API 是同步的，因此包一层 Connection。"""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """以 'online' 模式对异步引擎运行迁移。"""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        future=True,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
