"""公共 ID 生成：Postgres 函数包装 + SQLAlchemy 事件监听器。

DB 侧的 ``generate_public_id(prefix, workspace_id)`` plpgsql 函数
（由 Alembic 版本 ``0014_public_id_function`` 安装）为每个 (workspace, prefix)
对惰性创建一条 ``pubid_<workspace>_<prefix>`` 序列并返回
``prefix || '-' || nextval`` —— 见 docs/DATA_MODEL.md §8。

本模块：

1. 暴露 :func:`generate_public_id` —— 一个异步辅助函数，让服务 /
   种子脚本在 ``INSERT`` 之外需要公共 ID 时（例如预览 UI、试运行）
   直接调用该函数。
2. 为 :class:`TestCase`、:class:`Run`、:class:`Requirement` 与
   :class:`Defect` 注册 ``before_insert`` 监听器，从仓储层在 flush 前
   刚设置的瞬态属性 ``_workspace_id_for_pubid`` 填充 ``public_id``。
   监听器是**幂等**的：已预设的 ``public_id`` 保持不动（于是播种脚本 / 迁移
   可以固定指定 ID）。

瞬态 ``_workspace_id_for_pubid`` **不是**映射列 —— 它是实例上的
普通 Python 属性，携带监听器所需的工作区上下文（因为监听器
访问不到请求的 ContextVar）。为了让 mypy 严格模式通过，同时又不往 ORM 模型里塞
非映射的 Mapped[...] 声明，调用方用 :func:`set_workspace_id` 挂上它，
监听器再经 :func:`_get_workspace_id` 读回。

副作用导入：``divine_db/__init__.py`` 导入本模块，于是四个
``@event.listens_for(..., "before_insert")`` 装饰器在包导入时
执行。没有那次导入，监听器永远不会挂上。


"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import event, text

from divine_db.models.case import TestCase
from divine_db.models.defect import Defect
from divine_db.models.requirement import Requirement
from divine_db.models.run import Run

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Mapper


# --- 前缀映射（docs/DATA_MODEL.md §8） ---------------------------------------

_TC_PREFIX = "TC"
_RUN_PREFIX = "R"
_REQ_PREFIX = "REQ"
_DEFECT_PREFIX = "SUIT"

# 瞬态属性名。不是任何模型上的映射列 —— 由仓储层在 flush 前
# 设置到实例上（见下方 ``set_workspace_id``）。
_WS_ATTR = "_workspace_id_for_pubid"


# --- SQLite 兜底（本地模式） ----------------------------------------------
#
# SQLite 没有 plpgsql / 序列，所以本地模式为每个 (workspace, prefix) 保留一行
# 计数器，并用 UPSERT..RETURNING 原子递增。可见行为与
# Postgres 函数一致：首值 1000，之后 +1。
# 该表惰性创建，对齐函数的 CREATE SEQUENCE IF NOT
# EXISTS（bootstrap.create_local_schema 并不知道它）。

_SQLITE_COUNTER_DDL = text(
    "CREATE TABLE IF NOT EXISTS pubid_counters ("
    " workspace_id TEXT NOT NULL,"
    " prefix TEXT NOT NULL,"
    " n BIGINT NOT NULL,"
    " PRIMARY KEY (workspace_id, prefix))"
)

_SQLITE_NEXT = text(
    "INSERT INTO pubid_counters (workspace_id, prefix, n) VALUES (:w, :p, 1000) "
    "ON CONFLICT (workspace_id, prefix) DO UPDATE SET n = pubid_counters.n + 1 "
    "RETURNING n"
)


_PREFIX_TABLE: dict[str, str] = {
    _TC_PREFIX: "test_cases",
    _RUN_PREFIX: "runs",
    _REQ_PREFIX: "requirements",
    _DEFECT_PREFIX: "defects",
}


# --- 瞬态属性辅助函数 ---------------------------------------------------


def set_workspace_id(target: object, workspace_id: str) -> None:
    """挂上 ``before_insert`` 监听器所用的工作区上下文。

    用 ``object.__setattr__``，于是 mypy 永远看不到 SQLAlchemy 模型类上
    一个虚构属性（该属性确实是瞬态的 —— 从不声明为
    ``Mapped[...]``）。

    """
    object.__setattr__(target, _WS_ATTR, workspace_id)


def _get_workspace_id(target: object) -> str | None:
    return getattr(target, _WS_ATTR, None)


# --- 异步包装 ------------------------------------------------------------


async def generate_public_id(db: AsyncSession, prefix: str, workspace_id: str) -> str:
    """在 Postgres 上调用 ``generate_public_id(prefix, workspace_id)`` 并返回结果。

    按 docs/DATA_MODEL.md §8 的服务层包装。当代码需要在 ``INSERT`` 之外
    拿公共 ID 时使用（例如预览 UI）。插入则交由下方
    各模型的 ``before_insert`` 监听器透明处理。

    """
    bind = db.get_bind()
    if bind.dialect.name == "sqlite":
        await db.execute(_SQLITE_COUNTER_DDL)
        table = _PREFIX_TABLE.get(prefix)
        if table:
            offset = len(prefix) + 2
            max_in_table = (
                await db.execute(
                    text(
                        f"SELECT max(CAST(substr(public_id, :offset) AS INTEGER)) FROM {table} "
                        f"WHERE workspace_id = :w AND public_id GLOB :glob"
                    ),
                    {"offset": offset, "w": workspace_id, "glob": f"{prefix}-[0-9]*"},
                )
            ).scalar_one_or_none()
            if max_in_table is not None and max_in_table >= 1000:
                await db.execute(
                    text(
                        "INSERT INTO pubid_counters (workspace_id, prefix, n) VALUES (:w, :p, :n) "
                        "ON CONFLICT (workspace_id, prefix) DO UPDATE SET n = max(pubid_counters.n, :n)"
                    ),
                    {"w": workspace_id, "p": prefix, "n": int(max_in_table)},
                )
        while True:
            n = (await db.execute(_SQLITE_NEXT, {"w": workspace_id, "p": prefix})).scalar_one()
            candidate = f"{prefix}-{n}"
            if not table:
                return candidate
            exists = (
                await db.execute(
                    text(
                        f"SELECT 1 FROM {table} WHERE workspace_id = :w AND public_id = :pid LIMIT 1"
                    ),
                    {"w": workspace_id, "pid": candidate},
                )
            ).scalar_one_or_none()
            if not exists:
                return candidate
    row = await db.execute(
        text("SELECT generate_public_id(:p, :w) AS pid"),
        {"p": prefix, "w": workspace_id},
    )
    pid: str = row.scalar_one()
    return pid


# --- 监听器内部 -------------------------------------------------------


def _sqlite_allocate_public_id(conn: Connection, ws_id: str, prefix: str) -> str:
    """在 SQLite 中同步计数器并分配下一个唯一公共 ID。"""
    conn.execute(_SQLITE_COUNTER_DDL)
    table = _PREFIX_TABLE.get(prefix)
    if table:
        offset = len(prefix) + 2
        max_in_table = conn.execute(
            text(
                f"SELECT max(CAST(substr(public_id, :offset) AS INTEGER)) FROM {table} "
                f"WHERE workspace_id = :w AND public_id GLOB :glob"
            ),
            {"offset": offset, "w": ws_id, "glob": f"{prefix}-[0-9]*"},
        ).scalar_one_or_none()
        if max_in_table is not None and max_in_table >= 1000:
            conn.execute(
                text(
                    "INSERT INTO pubid_counters (workspace_id, prefix, n) VALUES (:w, :p, :n) "
                    "ON CONFLICT (workspace_id, prefix) DO UPDATE SET n = max(pubid_counters.n, :n)"
                ),
                {"w": ws_id, "p": prefix, "n": int(max_in_table)},
            )
    while True:
        n = conn.execute(_SQLITE_NEXT, {"w": ws_id, "p": prefix}).scalar_one()
        candidate = f"{prefix}-{n}"
        if not table:
            return candidate
        exists = conn.execute(
            text(f"SELECT 1 FROM {table} WHERE workspace_id = :w AND public_id = :pid LIMIT 1"),
            {"w": ws_id, "pid": candidate},
        ).scalar_one_or_none()
        if not exists:
            return candidate


def _assign_public_id(target: object, conn: Connection, prefix: str) -> None:
    """四个模型共用的 ``before_insert`` 主体。

    - ``target.public_id`` 已设置时提前返回（幂等 —— 让
      播种脚本/迁移能固定指定 ID），同时更新 SQLite 计数器，
      避免后续自动分配撞号。
    - 若仓储层忘了挂 ``_workspace_id_for_pubid``，抛
      ``RuntimeError``；缺失上下文属于程序员错误，
      应当大声失败，而不是静默地对占位值
      生成。

    """
    preset_pid = getattr(target, "public_id", None)
    if preset_pid:
        if conn.dialect.name == "sqlite":
            ws_id = _get_workspace_id(target)
            if ws_id and isinstance(preset_pid, str) and preset_pid.startswith(f"{prefix}-"):
                suffix = preset_pid[len(prefix) + 1 :]
                if suffix.isdigit():
                    conn.execute(_SQLITE_COUNTER_DDL)
                    conn.execute(
                        text(
                            "INSERT INTO pubid_counters (workspace_id, prefix, n) VALUES (:w, :p, :n) "
                            "ON CONFLICT (workspace_id, prefix) DO UPDATE SET n = max(pubid_counters.n, :n)"
                        ),
                        {"w": ws_id, "p": prefix, "n": int(suffix)},
                    )
        return
    ws_id = _get_workspace_id(target)
    if not ws_id:
        raise RuntimeError(
            f"{type(target).__name__}.public_id requires "
            f"{_WS_ATTR} transient attribute — set it via "
            "divine_db.public_id.set_workspace_id(target, workspace_id) "
            "before flush."
        )
    if conn.dialect.name == "sqlite":
        new_pid = _sqlite_allocate_public_id(conn, ws_id, prefix)
    else:
        new_pid = conn.execute(
            text("SELECT generate_public_id(:p, :w)"),
            {"p": prefix, "w": ws_id},
        ).scalar_one()
    object.__setattr__(target, "public_id", new_pid)


# --- 监听器 ----------------------------------------------------------------
#
# 每个监听器都是薄壳，把对应前缀委派给 ``_assign_public_id``。
# 按 SQLAlchemy 2 的事件签名，标注为 ``Mapper[Model]`` +
# ``Connection``。


@event.listens_for(TestCase, "before_insert")
def _tc_workspace_id(mapper: Mapper[TestCase], connection: Connection, target: TestCase) -> None:
    """从 suite -> project 链回填 ``test_cases.workspace_id``。

    阻塞项 #3：``public_id`` 按工作区唯一，所以该行需要
    它自己的工作区。生产环境会显式设置；本监听器为那些没设置的
    调用方（含测试播种脚本）从测试集推导 —— 测试集的 INSERT
    已在此连接上执行完（外键插入顺序），所以查找
    在同一事务内可解析。

    """
    if getattr(target, "workspace_id", None):
        return
    suite_id = getattr(target, "suite_id", None)
    if not suite_id:
        return
    ws_id = connection.execute(
        text(
            "SELECT p.workspace_id FROM suites s "
            "JOIN projects p ON p.id = s.project_id WHERE s.id = :sid"
        ),
        {"sid": suite_id},
    ).scalar_one_or_none()
    if ws_id is not None:
        object.__setattr__(target, "workspace_id", ws_id)


@event.listens_for(TestCase, "before_insert")
def _tc_public_id(mapper: Mapper[TestCase], connection: Connection, target: TestCase) -> None:
    _assign_public_id(target, connection, _TC_PREFIX)


@event.listens_for(Run, "before_insert")
def _run_workspace_id(mapper: Mapper[Run], connection: Connection, target: Run) -> None:
    """从项目回填 ``runs.workspace_id``（阻塞项 #3，按工作区 public_id）。"""
    if getattr(target, "workspace_id", None):
        return
    project_id = getattr(target, "project_id", None)
    if not project_id:
        return
    ws_id = connection.execute(
        text("SELECT workspace_id FROM projects WHERE id = :pid"),
        {"pid": project_id},
    ).scalar_one_or_none()
    if ws_id is not None:
        object.__setattr__(target, "workspace_id", ws_id)


@event.listens_for(Run, "before_insert")
def _run_public_id(mapper: Mapper[Run], connection: Connection, target: Run) -> None:
    _assign_public_id(target, connection, _RUN_PREFIX)


@event.listens_for(Requirement, "before_insert")
def _req_workspace_id(
    mapper: Mapper[Requirement], connection: Connection, target: Requirement
) -> None:
    """从项目回填 ``requirements.workspace_id``（阻塞项 #3）。"""
    if getattr(target, "workspace_id", None):
        return
    project_id = getattr(target, "project_id", None)
    if not project_id:
        return
    ws_id = connection.execute(
        text("SELECT workspace_id FROM projects WHERE id = :pid"),
        {"pid": project_id},
    ).scalar_one_or_none()
    if ws_id is not None:
        object.__setattr__(target, "workspace_id", ws_id)


@event.listens_for(Requirement, "before_insert")
def _req_public_id(
    mapper: Mapper[Requirement], connection: Connection, target: Requirement
) -> None:
    _assign_public_id(target, connection, _REQ_PREFIX)


@event.listens_for(Defect, "before_insert")
def _defect_public_id(mapper: Mapper[Defect], connection: Connection, target: Defect) -> None:
    _assign_public_id(target, connection, _DEFECT_PREFIX)
