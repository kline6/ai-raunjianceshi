"""按工作区、按前缀的 public-ID 生成器测试（Task 8）。

:func:`generate_public_id` plpgsql 函数（由 Alembic revision
``0014_public_id_function`` 安装）在首次使用时为每个
``(workspace, prefix)`` 组合创建一个 Postgres 序列，起点为 1000。
:mod:`divine_db.public_id` 中的 ``before_insert`` 监听器在各
模型的 flush 事件里调用该函数，于是 ``public_id`` 列被透明
填充。

PG 里的序列是**自主的**（CREATE SEQUENCE/nextval 在周围事务之外
提交），所以仅靠回滚隔离测试并不够 —— 每个测试都必须针对一个
新建的 ``workspace_id`` 运行，以获得自己的序列。下面的每个测试
都使用 :func:`make_workspace`，它每次调用都会生成一个唯一的
工作区行，从而保证序列是全新的。

"""

from __future__ import annotations

import pytest
from factories import make_project, make_suite, make_workspace
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.case import TestCase
from divine_db.public_id import generate_public_id, set_workspace_id
from divine_db.repositories.runs import RunCreate, RunRepo
from divine_db.repositories.test_cases import TestCaseCreate, TestCaseRepo
from divine_shared.domain.enums import CaseSource, RunTrigger


@pytest.mark.asyncio
async def test_generate_public_id_increments_per_workspace_prefix(
    session: AsyncSession,
) -> None:
    """序列按 (workspace, prefix) 划分；每个起点为 1000。

    ws_A 收到 3 条插入的用例（TC-1000/1001/1002 —— 由监听器驱动）外加一次
    执行（R-1000 —— 另一个前缀）。ws_B 的独立序列通过
    :func:`generate_public_id` 包装函数来验证，而不是用 INSERT，因为
    ``test_cases.public_id`` 的 UNIQUE 索引目前是表级全局的（在
    revision 0005 加入），所以从 ws_B 插入冲突的 ``TC-1000`` 会让
    约束失败，尽管序列本身是按工作区的。该包装函数仍能证明序列
    是独立的（对 ws_B 返回 1000）。

    """
    ws_a = await make_workspace(session, name="WS-A")
    ws_b = await make_workspace(session, name="WS-B")
    project_a = await make_project(session, workspace=ws_a)
    suite_a = await make_suite(session, project=project_a)

    case_repo = TestCaseRepo(session)

    # ws_A 中 3 条用例 → TC-1000、TC-1001、TC-1002（监听器分配）。
    pids_a: list[str] = []
    for n in range(3):
        case = await case_repo.create(
            TestCaseCreate(suite_id=suite_a.id, name=f"A-{n}", source=CaseSource.MANUAL),
            workspace_id=ws_a.id,
        )
        pids_a.append(case.public_id)
    assert pids_a == ["TC-1000", "TC-1001", "TC-1002"]

    # ws_B 的 TC 序列是独立的 → 1000（通过异步包装函数验证，
    # 为什么不在这里 INSERT 见 docstring）。
    pid_b = await generate_public_id(session, "TC", ws_b.id)
    assert pid_b == "TC-1000"

    # ws_A 中 1 次执行 → R-1000（不同前缀即使在同一工作区内也
    # 有自己的序列）。
    run_repo = RunRepo(session)
    run_a = await run_repo.create(
        RunCreate(
            project_id=project_a.id,
            name="run-0",
            trigger=RunTrigger.MANUAL,
        ),
        workspace_id=ws_a.id,
    )
    assert run_a.public_id == "R-1000"


@pytest.mark.asyncio
async def test_generate_public_id_missing_workspace_raises(
    session: AsyncSession,
) -> None:
    """不带 ``_workspace_id_for_pubid`` 就插入属于编程错误。"""
    ws = await make_workspace(session, name="WS-Missing")
    project = await make_project(session, workspace=ws)
    suite = await make_suite(session, project=project)

    case = TestCase(suite_id=suite.id, name="orphan", source=CaseSource.MANUAL)
    session.add(case)
    with pytest.raises(RuntimeError, match=r"_workspace_id_for_pubid"):
        await session.flush()
    # 回滚失败的 flush，好让会话可以继续复用；外层 fixture
    # 在 teardown 也会回滚，但我们不想留下一个待处理 flush。
    await session.rollback()


@pytest.mark.asyncio
async def test_generate_public_id_idempotent_when_already_set(
    session: AsyncSession,
) -> None:
    """预先设置的 ``public_id`` 保持原样（播种脚本 / 迁移可能固定 ID）。"""
    ws = await make_workspace(session, name="WS-Idem")
    project = await make_project(session, workspace=ws)
    suite = await make_suite(session, project=project)

    pinned = "TC-9999"
    case = TestCase(
        suite_id=suite.id,
        name="pinned",
        source=CaseSource.MANUAL,
        public_id=pinned,
    )
    # 即便设置了瞬态属性，监听器也会提前返回，因为
    # ``public_id`` 已经有值。
    set_workspace_id(case, ws.id)
    session.add(case)
    await session.flush()

    assert case.public_id == pinned


@pytest.mark.asyncio
async def test_generate_public_id_async_wrapper(session: AsyncSession) -> None:
    """异步包装函数直接调用该函数（在 INSERT 之外使用）。"""
    ws = await make_workspace(session, name="WS-Direct")
    first = await generate_public_id(session, "TC", ws.id)
    second = await generate_public_id(session, "TC", ws.id)
    other_prefix = await generate_public_id(session, "R", ws.id)
    assert first == "TC-1000"
    assert second == "TC-1001"
    assert other_prefix == "R-1000"
