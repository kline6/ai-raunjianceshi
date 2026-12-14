"""审计日志基础设施 —— 请求上下文 + SQLAlchemy 变更监听器。

每一次由 SQLAlchemy 针对 :class:`~sqlalchemy.orm.Session` flush 的变更都会
发出一条只追加的 ``AuditLog`` 行，记录 ``(workspace_id, user_id, action,
resource_type, resource_id, metadata=before/after diff, ip_address, user_agent)``。

请求作用域的归属信息（谁 / 从哪来）通过 ``ContextVar`` 带外传递，
这样监听器就保持为纯粹的全局钩子，不需要任何 DI 管线。ASGI
中间件（``divine_api.middleware.audit``）按请求设置它；后台
任务 / Alembic 迁移不设置，因此不会被审计。

监听器的位置：
  我们挂 ``after_flush``（而不是 ``before_flush``），因为 INSERT 的行只有在
  flush 之后才拿到由服务端解析 / 默认生成的主键。我们在处理器里添加的
  ``AuditLog`` 行会被 SQLAlchemy 安排到下一次 flush。``audit_logs`` 故意不在
  :data:`AUDITED_TABLES` 里，所以审计插入不会再次触发记录 —— 不会无限递归。
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Protocol

from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import get_history


class _AuditWriteSession(Protocol):
    """:func:`write_audit` 所需的 :class:`~sqlalchemy.ext.asyncio.AsyncSession` 子集。

    声明成 Protocol，好让 MCP invoker（以及其它在测试里驱动自己那套
    session 形状对象的调用方）能在不继承 SQLAlchemy 的情况下传入
    记录桩件。真实的 :class:`AsyncSession` 在结构上满足
    这个 Protocol —— ``add`` 与（可选的）``commit`` 都
    对得上。
    """

    def add(self, instance: object) -> None: ...


@dataclass
class AuditContext:
    """审计行的请求作用域归属信息。任何字段都可以是 ``None``。"""

    user_id: str | None
    workspace_id: str | None
    ip_address: str | None
    user_agent: str | None


audit_ctx: ContextVar[AuditContext | None] = ContextVar("audit_ctx", default=None)


def coerce_user_id(value: str | None) -> uuid.UUID | None:
    """``AuditLog.user_id`` 是 ``UUID(as_uuid=True)``；调用方手里是字符串。

    Postgres 驱动会在绑定时把 str→uuid 转换，但 SQLite 的 Uuid 绑定
    处理器会对值调 ``.hex``，遇到 str 就崩 —— 所以每一处
    ``AuditLog`` 构造点都必须经这个辅助函数转换。公开是因为
    直接构造 ``AuditLog`` 行的服务（批量测试用例
    路径）也需要它。

    非 UUID 的参与者（MCP invoker 的 ``actor_user_id`` 文档写的是
    "human-or-system"，可能是符号 id）永远进不了 UUID
    列：它们被丢弃成 ``None``，于是审计行仍然能落库，而不是
    让整个变更失败。
    """
    if not value:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


# 可变领域表的显式白名单。``audit_logs`` 被有意
# 排除，于是监听器绝不会记录自己的写入（递归防护）。
AUDITED_TABLES: frozenset[str] = frozenset(
    {
        "test_cases",
        "test_steps",
        "case_tags",
        "runs",
        "run_steps",
        "artifacts",
        "defects",
        "external_issues",
        "requirements",
        "requirement_links",
        "integrations",
        "documents",
        "document_chunks",
        "llm_configs",
        "workspace_capabilities",
        "mcp_providers",
        "memberships",
        "projects",
        "suites",
        "workspace_variables",
        "suite_variables",
    }
)


def _serialize_for_diff(value: object) -> object:
    """单个审计 diff 值的 JSON 安全表示。

    ``metadata_json`` 经 psycopg 默认编码器落进 ``JSONB`` 列，
    而它处理不了 ``datetime``/``date`` 或任意对象。我们在这里做
    归一化，免得某个被跟踪属性刚好是时间戳时（大多数行至少有一个）
    监听器把周围的事务炸掉。StrEnum / IntEnum 值走它们的 ``.value``，
    于是 JSON 输出就是 API 其余部分已经在用的那种
    线上友好的字符串。
    """
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return str(value)  # 意外类型的最后兜底字符串化


def _diff(target: object, mapper_attrs: list[str]) -> dict[str, list[object]]:
    """为每个发生变化的列属性返回 ``{attr: [old, new]}``。

    用 :func:`sqlalchemy.orm.attributes.get_history`；当属性历史报告
    非空的 ``deleted``（旧值）或 ``added``（新值）桶时即视为
    已变化。``old``/``new`` 从其单元素列表中解包出来，
    再经过 :func:`_serialize_for_diff`，于是得到的 dict 能干净地
    序列化进 ``metadata_json`` 这个 ``JSONB`` 列。
    """
    changes: dict[str, list[object]] = {}
    for attr in mapper_attrs:
        history = get_history(target, attr)
        if not history.has_changes():
            continue
        old = history.deleted[0] if history.deleted else None
        new = history.added[0] if history.added else None
        changes[attr] = [_serialize_for_diff(old), _serialize_for_diff(new)]
    return changes


def _column_attrs(target: object) -> list[str]:
    """``target`` 的映射列属性键（不含关系）。"""
    mapper = getattr(type(target), "__mapper__", None)
    if mapper is None:
        return []
    return [col.key for col in mapper.column_attrs]


def _record(session: Session, target: object, action: str) -> None:
    """为 ``target`` 添加一行 ``AuditLog``，除非它应被跳过。

    没有请求上下文（后台 / 迁移写入）、没有绑定工作区、
    或目标表不在 :data:`AUDITED_TABLES` 里时跳过。
    """
    ctx = audit_ctx.get()
    if ctx is None or ctx.workspace_id is None:
        return  # 后台任务 / 迁移跳过
    tablename = getattr(target, "__tablename__", None)
    if tablename not in AUDITED_TABLES:
        return

    from divine_db.models.audit import AuditLog  # 延迟导入以避免循环

    resource_id = getattr(target, "public_id", None) or getattr(target, "id", None)
    meta: dict[str, dict[str, list[object]]] | None = (
        {"changes": _diff(target, _column_attrs(target))} if action == "update" else None
    )
    row = AuditLog(
        workspace_id=ctx.workspace_id,
        user_id=coerce_user_id(ctx.user_id),
        action=action,
        resource_type=tablename,
        resource_id=str(resource_id),
        metadata_json=meta,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    session.add(row)


@event.listens_for(Session, "after_flush")
def _after_flush(session: Session, flush_context: object) -> None:
    """为本次 flush 中每个被修改的对象记录 insert/update/delete。"""
    for obj in session.new:
        _record(session, obj, "insert")
    for obj in session.dirty:
        if session.is_modified(obj, include_collections=False):
            _record(session, obj, "update")
    for obj in session.deleted:
        _record(session, obj, "delete")


async def write_audit(
    session: _AuditWriteSession,
    *,
    workspace_id: str | None,
    user_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str,
    metadata: dict[str, object] | None = None,
) -> None:
    """显式追加一行 ``AuditLog``（在 flush 监听器之外）。

        仅账户级事件使用 ``workspace_id=None``；工作区审计不会返回这类记录。

        :func:`_after_flush` 监听器记录针对 :data:`AUDITED_TABLES` 中
        表的变更。不对应领域表变更的副作用事件 —— 例如 MCP invoker 的
        ``mcp.invoke``、认证服务的登录尝试 —— 需要显式追加。这个
        辅助函数就是做这件事的规范方式：调用方掌握 session + commit，于是
        审计行参与周围的事务。

    ``resource_type`` 是自由格式（例如 ``"mcp_provider"``、``"session"``），
        并且有意不限制在 :data:`AUDITED_TABLES` —— 那些是监听器看
        的领域表，而副作用事件记录的是逻辑上的资源
        类别，它们可能没有底层的可变行。
    """
    from divine_db.models.audit import AuditLog  # 延迟导入以避免循环

    row = AuditLog(
        workspace_id=workspace_id,
        user_id=coerce_user_id(user_id),
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        metadata_json=metadata,
    )
    session.add(row)
