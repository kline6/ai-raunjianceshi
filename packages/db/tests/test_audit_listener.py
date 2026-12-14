"""全局 ``after_flush`` 审计监听器测试（Task 6）。

该监听器是导入 ``divine_db`` 的副作用（见
``divine_db/__init__.py``）。这些测试通过针对 Postgres testcontainer 的
真实会话写入来检验它 —— 不涉及 HTTP。归属信息通过直接
设置 :data:`divine_db.audit.audit_ctx` 注入（运行时那是 ASGI 中间件的
角色），并且总在 ``finally`` 里重置，于是测试之间绝不会有上下文
泄漏。

"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from factories import (
    make_defect,
    make_project,
    make_run,
    make_suite,
    make_test_case,
    make_user,
    make_workspace,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import AuditContext, audit_ctx
from divine_db.models.audit import AuditLog
from divine_db.models.workspace import Workspace
from divine_shared.domain.enums import DefectStatus


@pytest_asyncio.fixture
async def workspace(session: AsyncSession) -> Workspace:
    return await make_workspace(session)


@pytest_asyncio.fixture
async def bound_ctx(workspace: Workspace) -> AsyncIterator[AuditContext]:
    """在一个测试期间绑定一个类请求的审计上下文。"""
    ctx = AuditContext(
        user_id=None,
        workspace_id=workspace.id,
        ip_address="10.0.0.1",
        user_agent="pytest-agent",
    )
    token = audit_ctx.set(ctx)
    try:
        yield ctx
    finally:
        audit_ctx.reset(token)


async def _audit_rows(session: AsyncSession, resource_id: str) -> list[AuditLog]:
    await session.flush()
    result = await session.scalars(select(AuditLog).where(AuditLog.resource_id == resource_id))
    return list(result)


@pytest.mark.asyncio
async def test_audit_listener_inserts_row_on_create(
    session: AsyncSession, workspace: Workspace, bound_ctx: AuditContext
) -> None:
    project = await make_project(session, workspace=workspace)
    suite = await make_suite(session, project=project)
    case = await make_test_case(session, suite=suite)

    rows = await _audit_rows(session, case.public_id)
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "insert"
    assert row.resource_type == "test_cases"
    assert row.resource_id == case.public_id
    assert row.workspace_id == workspace.id
    assert row.ip_address == "10.0.0.1"
    assert row.user_agent == "pytest-agent"
    assert row.metadata_json is None


@pytest.mark.asyncio
async def test_audit_listener_skips_unaudited_table(
    session: AsyncSession, bound_ctx: AuditContext
) -> None:
    # ``users`` 不在 AUDITED_TABLES 里 → 不产生审计行。
    user = await make_user(session)
    rows = await _audit_rows(session, str(user.id))
    assert rows == []


@pytest.mark.asyncio
async def test_audit_listener_no_context_skips(session: AsyncSession, workspace: Workspace) -> None:
    # 没有 bound_ctx fixture → audit_ctx 为 None → 监听器提前返回。
    assert audit_ctx.get() is None
    project = await make_project(session, workspace=workspace)
    suite = await make_suite(session, project=project)
    case = await make_test_case(session, suite=suite)

    rows = await _audit_rows(session, case.public_id)
    assert rows == []


@pytest.mark.asyncio
async def test_audit_listener_update_captures_changes(
    session: AsyncSession, workspace: Workspace, bound_ctx: AuditContext
) -> None:
    defect = await make_defect(session, workspace=workspace, status=DefectStatus.OPEN)
    # 删掉插入产生的审计行，好让断言只针对下面的更新。
    await session.flush()

    defect.status = DefectStatus.IN_PROGRESS
    await session.flush()

    result = await session.scalars(
        select(AuditLog).where(
            AuditLog.resource_id == defect.public_id, AuditLog.action == "update"
        )
    )
    rows = list(result)
    assert len(rows) == 1
    assert rows[0].metadata_json == {"changes": {"status": ["OPEN", "IN_PROGRESS"]}}


@pytest.mark.asyncio
async def test_audit_diff_serializes_datetime(
    session: AsyncSession, workspace: Workspace, bound_ctx: AuditContext
) -> None:
    """更新 datetime 列必须产出 ISO 字符串，而不是裸 datetime。

    ``metadata_json`` 落在 ``JSONB`` 列里 —— psycopg 的默认编码器
    无法序列化 ``datetime`` 实例，所以缺了 :func:`_serialize_for_diff`
    周围的 flush 就会崩。我们断言记录的 diff 存的是
    ISO 8601 字符串，审计读取端可以直接渲染。

    """
    project = await make_project(session, workspace=workspace)
    run = await make_run(session, project=project)
    # 删掉插入产生的审计行，好让断言只针对下面的更新。
    await session.flush()

    started_at = datetime(2026, 5, 28, 12, 0, 0, tzinfo=UTC)
    run.started_at = started_at
    await session.flush()

    result = await session.scalars(
        select(AuditLog).where(AuditLog.resource_id == run.public_id, AuditLog.action == "update")
    )
    rows = list(result)
    assert len(rows) == 1
    assert rows[0].metadata_json is not None
    changes = rows[0].metadata_json["changes"]
    assert changes["started_at"] == [None, started_at.isoformat()]


@pytest.mark.asyncio
async def test_audit_listener_delete_records(
    session: AsyncSession, workspace: Workspace, bound_ctx: AuditContext
) -> None:
    defect = await make_defect(session, workspace=workspace)
    public_id = defect.public_id
    await session.flush()

    await session.delete(defect)
    await session.flush()

    result = await session.scalars(
        select(AuditLog).where(AuditLog.resource_id == public_id, AuditLog.action == "delete")
    )
    rows = list(result)
    assert len(rows) == 1
    assert rows[0].resource_type == "defects"
