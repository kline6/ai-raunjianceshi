"""内置 ``postgres-mcp`` 服务商（M1c Task 8）。

包装 ``psycopg`` 异步的进程内 MCP 服务器 —— 提供确定性执行器
在 DATA 层级步骤使用的六个工具：

``db.query``
    执行参数化语句。``SELECT`` 返回行集为
    ``list[dict]``（列名 → 值）；DML 返回 ``{"affected": rowcount}``。

``db.exec``
    执行 DDL / DML，且不期待行。返回 ``{"affected": rowcount}``。

``db.insert(table, row)``
    参数化 ``INSERT``，其标识符经
    :class:`psycopg.sql.Identifier` 处理，于是恶意的 ``table`` / 列名
    无法突破 SQL 字符串。

``db.delete(table, where)``
    参数化 ``DELETE``，同样的标识符安全契约。

``db.assert_row_exists(table, where)``
    ``SELECT COUNT(*)`` 后断言 ``count >= 1``。失败呈现为
    :class:`McpToolFailed`（``isError=true`` 内容）—— 执行器把该
    步骤记为 ``FAIL`` 而不是 ``ERROR``。

``db.assert_row_count(table, where, count)``
    同上，但使用精确匹配断言。

设计说明
--------
* **每服务商一个连接池。** 每个 :class:`McpProviderConfig` 按
  模块级 :class:`psycopg_pool.AsyncConnectionPool` 为键，于是同一次执行内
  重复的工具调用复用热连接。连接池经 :func:`close_all_pools` 显式拆除
  （测试在集成执行之间这么做）—— :meth:`PostgresBundledServer.aclose`
  钩子*不*关闭连接池，因为多个会话可在同一服务商生命周期内共享它。

* **SQL 注入缓解。** 标识符（表名，来自 ``row``/``where`` JSON
的列名）都用 :class:`psycopg.sql.Identifier` 包裹；值以位置参数
  ``%s`` 传入。于是 ``{"name": "Robert'); DROP TABLE students; --"}``
  这样的 ``where`` 载荷会作为绑定值落地，绝不会成为
  带内 SQL。

* **DSN 来源。** ``config_json["dsn"]`` 优先；对历史规格
回退到 :attr:`McpProviderConfig.endpoint`。哨值
  ``in-process://*`` 端点（由 :data:`BUILTIN_SPECS` 使用）
  视为「未配置 DSN」并抛错，好让工作区运维者
  察觉。

"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from contextlib import ExitStack
from typing import TYPE_CHECKING, Any

import psycopg
import psycopg_pool
from anyio.from_thread import BlockingPortal, start_blocking_portal
from mcp.types import TextContent, Tool
from psycopg import sql as psql

from divine_mcp.bundled.in_process_runtime import (
    BundledServer,
    register_bundled_builder,
)

if TYPE_CHECKING:
    from divine_mcp.models import McpProviderConfig


#: 内置服务商的注册名 —— 与
#: :data:`divine_mcp.providers.builtin_specs.BUILTIN_SPECS` 中的条目一致。
PROVIDER_NAME = "postgres-mcp"

#: Task 8 规格元数据通告的 ``kind``。与路由使用的内置
#: ``kind="db"`` 值相互独立 —— 保持分离，好让本模块暴露的规格
#: 能被测试与 ZERO 层级 UI 内省，而不耦合到
#: 路由语义。
PROVIDER_KIND = "postgres-mcp"


# 模块级连接池注册表，以 (provider.id, dsn) 为键，于是同一工作区中
# 指向不同 DSN 的两个服务商不会碰撞，pytest 下
# 重新导入本模块也不会重复打开连接池。
_POOLS: dict[str, psycopg_pool.AsyncConnectionPool] = {}

# Windows 的 Proactor 支持 stdio 子进程，psycopg 却必须使用 Selector。
# 只把数据库协程交给独立的 Selector，避免改变进程的事件循环策略。
_portal: BlockingPortal | None = None
_portal_stack = ExitStack()
_portal_lock = threading.Lock()


def _postgres_portal() -> BlockingPortal:
    global _portal
    with _portal_lock:
        if _portal is None:
            _portal = _portal_stack.enter_context(
                start_blocking_portal(
                    backend_options={"loop_factory": asyncio.SelectorEventLoop},
                    name="divine-postgres",
                )
            )
        return _portal


def _pool_key(provider_id: str, dsn: str) -> str:
    return f"{provider_id}:{dsn}"


def _resolve_dsn(provider: McpProviderConfig) -> str:
    """从 ``provider.config_json`` / ``endpoint`` 中取出 libpq DSN。

    Raises:
        RuntimeError: 未配置 DSN（``in-process://*`` 哨值算作
            未配置，因为执行器用它表示「尚未有活目标的内置
            内置项」）。

    """
    dsn = provider.config_json.get("dsn") or provider.endpoint or ""
    if not dsn or dsn.startswith("in-process://"):
        raise RuntimeError(f"postgres-mcp provider {provider.name!r} requires config_json.dsn")
    return dsn


async def _get_pool(provider: McpProviderConfig) -> psycopg_pool.AsyncConnectionPool:
    """返回（或惰性打开）``provider`` 的共享连接池。"""
    dsn = _resolve_dsn(provider)
    key = _pool_key(provider.id, dsn)
    pool = _POOLS.get(key)
    if pool is None:
        pool = psycopg_pool.AsyncConnectionPool(
            dsn,
            min_size=0,
            max_size=max(1, provider.max_sessions),
            open=False,
        )
        await pool.open()
        _POOLS[key] = pool
    return pool


async def close_all_pools() -> None:
    """关闭本模块打开过的每个连接池。测试在 teardown 时调用。"""
    global _portal
    if _portal is not None:
        try:
            await asyncio.wrap_future(_portal.start_task_soon(_close_pools))
        finally:
            _portal = None
            _portal_stack.close()
    else:
        await _close_pools()


async def _close_pools() -> None:
    for pool in list(_POOLS.values()):
        with _ignoring_closed():
            await pool.close()
    _POOLS.clear()


class _ignoring_closed:
    """重复关闭时吞掉 ``psycopg_pool.PoolClosed``。"""

    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type: type[BaseException] | None, *_: object) -> bool:
        return exc_type is not None and issubclass(exc_type, psycopg_pool.PoolClosed)


# ---------------------------------------------------------------------------
# SQL 构造器
# ---------------------------------------------------------------------------


def _build_insert(table: str, row: dict[str, Any]) -> tuple[psql.Composed, list[Any]]:
    """用 :class:`psql.Identifier` 构造参数化 ``INSERT``。

    Raises:
        ValueError: ``row`` 为空（没有东西可插入）。

    """
    if not row:
        raise ValueError("db.insert requires at least one column in row_json")
    columns = list(row.keys())
    stmt = psql.SQL("INSERT INTO {table} ({cols}) VALUES ({vals})").format(
        table=psql.Identifier(table),
        cols=psql.SQL(", ").join(psql.Identifier(c) for c in columns),
        vals=psql.SQL(", ").join(psql.Placeholder() for _ in columns),
    )
    return stmt, [row[c] for c in columns]


def _build_where(where: dict[str, Any]) -> tuple[psql.Composable, list[Any]]:
    """从 JSON dict 构造参数化 ``WHERE`` 子句。

    当 ``where`` 为空时返回 ``(empty_sql, [])``，好让调用方为
    ``db.delete`` / ``db.assert_row_count`` 组合出「匹配所有行」的语义。

    """
    if not where:
        return psql.SQL(""), []
    keys = list(where.keys())
    clauses = psql.SQL(" AND ").join(
        psql.SQL("{col} = {val}").format(col=psql.Identifier(k), val=psql.Placeholder())
        for k in keys
    )
    return clauses, [where[k] for k in keys]


def _build_delete(table: str, where: dict[str, Any]) -> tuple[psql.Composed, list[Any]]:
    where_sql, params = _build_where(where)
    if where:
        stmt = psql.SQL("DELETE FROM {table} WHERE {where}").format(
            table=psql.Identifier(table),
            where=where_sql,
        )
    else:
        stmt = psql.SQL("DELETE FROM {table}").format(table=psql.Identifier(table))
    return stmt, params


def _build_count(table: str, where: dict[str, Any]) -> tuple[psql.Composed, list[Any]]:
    where_sql, params = _build_where(where)
    if where:
        stmt = psql.SQL("SELECT COUNT(*) AS count FROM {table} WHERE {where}").format(
            table=psql.Identifier(table),
            where=where_sql,
        )
    else:
        stmt = psql.SQL("SELECT COUNT(*) AS count FROM {table}").format(
            table=psql.Identifier(table),
        )
    return stmt, params


# ---------------------------------------------------------------------------
# 工具 schema
# ---------------------------------------------------------------------------


def _tool_schemas() -> list[Tool]:
    string_schema: dict[str, Any] = {"type": "string"}
    object_schema: dict[str, Any] = {"type": "object"}
    array_schema: dict[str, Any] = {"type": "array"}
    int_schema: dict[str, Any] = {"type": "integer"}
    return [
        Tool(
            name="db.query",
            description="Execute a parameterized SELECT; returns rows as list[dict].",
            input_schema={
                "type": "object",
                "required": ["sql"],
                "properties": {
                    "sql": string_schema,
                    "params": array_schema,
                    "return_rows": {"type": "boolean"},
                },
            },
        ),
        Tool(
            name="db.exec",
            description="Execute a DML / DDL statement; returns affected rowcount.",
            input_schema={
                "type": "object",
                "required": ["sql"],
                "properties": {"sql": string_schema, "params": array_schema},
            },
        ),
        Tool(
            name="db.insert",
            description="Parameterized INSERT keyed by column->value.",
            input_schema={
                "type": "object",
                "required": ["table", "row"],
                "properties": {"table": string_schema, "row": object_schema},
            },
        ),
        Tool(
            name="db.delete",
            description="Parameterized DELETE keyed by column->value WHERE.",
            input_schema={
                "type": "object",
                "required": ["table", "where"],
                "properties": {"table": string_schema, "where": object_schema},
            },
        ),
        Tool(
            name="db.assert_row_exists",
            description="Assert >=1 row matches the WHERE filter.",
            input_schema={
                "type": "object",
                "required": ["table", "where"],
                "properties": {"table": string_schema, "where": object_schema},
            },
        ),
        Tool(
            name="db.assert_row_count",
            description="Assert an exact row count matches the WHERE filter.",
            input_schema={
                "type": "object",
                "required": ["table", "where", "count"],
                "properties": {
                    "table": string_schema,
                    "where": object_schema,
                    "count": int_schema,
                },
            },
        ),
    ]


# ---------------------------------------------------------------------------
# 内置服务器
# ---------------------------------------------------------------------------


class PostgresBundledServer:
    """由 :class:`AsyncConnectionPool` 支撑的进程内 MCP 服务器。

    遵循 :class:`divine_mcp.bundled.in_process_runtime.BundledServer`。

    """

    def __init__(self, provider: McpProviderConfig) -> None:
        self._provider = provider

    async def list_tools(self) -> list[Tool]:
        return _tool_schemas()

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> list[TextContent]:
        if sys.platform == "win32":
            task = _postgres_portal().start_task_soon(self._dispatch, name, arguments)
            return await asyncio.wrap_future(task)
        return await self._dispatch(name, arguments)

    async def _dispatch(self, name: str, arguments: dict[str, Any]) -> list[TextContent]:
        pool = await _get_pool(self._provider)
        async with pool.connection() as conn:
            if name == "db.query":
                return await self._tool_query(conn, arguments)
            if name == "db.exec":
                return await self._tool_exec(conn, arguments)
            if name == "db.insert":
                return await self._tool_insert(conn, arguments)
            if name == "db.delete":
                return await self._tool_delete(conn, arguments)
            if name == "db.assert_row_exists":
                return await self._tool_assert_row_exists(conn, arguments)
            if name == "db.assert_row_count":
                return await self._tool_assert_row_count(conn, arguments)
        raise ValueError(f"unknown postgres-mcp tool: {name!r}")

    async def aclose(self) -> None:
        # 对同一服务商，连接池跨会话共享 —— 见模块 docstring。
        return None

    # ------------------------------------------------------------------ 工具

    async def _tool_query(
        self, conn: psycopg.AsyncConnection[Any], args: dict[str, Any]
    ) -> list[TextContent]:
        sql_text = self._require_str(args, "sql")
        params = args.get("params") or []
        return_rows = bool(args.get("return_rows", True))
        async with conn.cursor() as cur:
            await cur.execute(sql_text, params)
            if return_rows and cur.description is not None:
                cols = [c.name for c in cur.description]
                rows = [dict(zip(cols, row, strict=False)) for row in await cur.fetchall()]
                return [TextContent(type="text", text=json.dumps(rows, default=str))]
            return [TextContent(type="text", text=json.dumps({"affected": cur.rowcount}))]

    async def _tool_exec(
        self, conn: psycopg.AsyncConnection[Any], args: dict[str, Any]
    ) -> list[TextContent]:
        sql_text = self._require_str(args, "sql")
        params = args.get("params") or []
        async with conn.cursor() as cur:
            await cur.execute(sql_text, params)
            return [TextContent(type="text", text=json.dumps({"affected": cur.rowcount}))]

    async def _tool_insert(
        self, conn: psycopg.AsyncConnection[Any], args: dict[str, Any]
    ) -> list[TextContent]:
        table = self._require_str(args, "table")
        row = self._require_dict(args, "row")
        stmt, params = _build_insert(table, row)
        async with conn.cursor() as cur:
            await cur.execute(stmt, params)
            return [TextContent(type="text", text=json.dumps({"affected": cur.rowcount}))]

    async def _tool_delete(
        self, conn: psycopg.AsyncConnection[Any], args: dict[str, Any]
    ) -> list[TextContent]:
        table = self._require_str(args, "table")
        where = self._require_dict(args, "where")
        stmt, params = _build_delete(table, where)
        async with conn.cursor() as cur:
            await cur.execute(stmt, params)
            return [TextContent(type="text", text=json.dumps({"affected": cur.rowcount}))]

    async def _tool_assert_row_exists(
        self, conn: psycopg.AsyncConnection[Any], args: dict[str, Any]
    ) -> list[TextContent]:
        table = self._require_str(args, "table")
        where = self._require_dict(args, "where")
        count = await self._fetch_count(conn, table, where)
        if count < 1:
            raise AssertionError(f"db.assert_row_exists: no rows in {table!r} matching {where!r}")
        return [TextContent(type="text", text=json.dumps({"ok": True, "count": count}))]

    async def _tool_assert_row_count(
        self, conn: psycopg.AsyncConnection[Any], args: dict[str, Any]
    ) -> list[TextContent]:
        table = self._require_str(args, "table")
        where = self._require_dict(args, "where")
        expected = args.get("count")
        if not isinstance(expected, int):
            raise ValueError("db.assert_row_count requires integer 'count'")
        actual = await self._fetch_count(conn, table, where)
        if actual != expected:
            raise AssertionError(
                f"db.assert_row_count: expected {expected} got {actual} "
                f"in {table!r} matching {where!r}"
            )
        return [TextContent(type="text", text=json.dumps({"ok": True, "count": actual}))]

    # ------------------------------------------------------------- 辅助函数

    async def _fetch_count(
        self,
        conn: psycopg.AsyncConnection[Any],
        table: str,
        where: dict[str, Any],
    ) -> int:
        stmt, params = _build_count(table, where)
        async with conn.cursor() as cur:
            await cur.execute(stmt, params)
            row = await cur.fetchone()
            if row is None:
                return 0
            value = row[0]
            return int(value) if value is not None else 0

    @staticmethod
    def _require_str(args: dict[str, Any], key: str) -> str:
        value = args.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"missing or invalid {key!r} argument")
        return value

    @staticmethod
    def _require_dict(args: dict[str, Any], key: str) -> dict[str, Any]:
        value = args.get(key)
        if not isinstance(value, dict):
            raise ValueError(f"missing or invalid {key!r} argument (expected object)")
        return value


def build_postgres_server(provider: McpProviderConfig) -> BundledServer:
    """供 :data:`BUNDLED_BUILDERS` 使用的工厂。"""
    return PostgresBundledServer(provider)


# 在导入时注册 —— 客户端打开进程内会话时，
# :mod:`divine_mcp.bundled.in_process_runtime` 会以 ``provider.name``
# 为键查找该构建器。
register_bundled_builder(PROVIDER_NAME, build_postgres_server)
