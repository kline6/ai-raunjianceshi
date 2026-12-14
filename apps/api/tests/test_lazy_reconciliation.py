"""针对延迟读取时的重合校正和中断运行恢复的测试。

模拟笔记本电脑休眠场景：
1. 短休眠（<3分钟）：运行保持 RUNNING 状态，延迟重合校正不会触发（解释为什么短休眠后可以恢复）。
2. 长休眠（>15分钟）：运行在下次读取时带有元数据的状态变为 INTERRUPTED。
3. 恢复剩余部分：在中断运行上重新运行选择未执行的测试用例。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from divine_api.routers.runs import _reconcile_lazy_interrupted_run
from divine_db.models.run import Run, RunStep
from divine_shared.domain.enums import RunStatus, RunTrigger


def _make_run(
    *,
    status: RunStatus = RunStatus.RUNNING,
    updated_at: datetime | None = None,
    started_at: datetime | None = None,
    created_at: datetime | None = None,
    selection: list[dict[str, object]] | None = None,
) -> Run:
    now = datetime.now(UTC)
    run = Run()
    run.id = "run-test-1"
    run.public_id = "RUN-1001"
    run.project_id = "prj-test"
    run.name = "Sleep Simulation Run"
    run.status = status
    run.trigger = RunTrigger.MANUAL
    run.env = "staging"
    run.created_at = created_at or (now - timedelta(minutes=25))
    run.started_at = started_at or (now - timedelta(minutes=25))
    run.updated_at = updated_at or (now - timedelta(minutes=20))
    run.completed_at = None
    run.duration_ms = None
    run.metadata_json = {"selection": selection or []}
    return run


@pytest.mark.asyncio
async def test_short_sleep_under_15m_stays_running() -> None:
    """短暂的睡眠（< 15 分钟断点）不会触发懒惰的重新调整。

    这会重现并验证为什么当用户睡眠/关闭他们的笔记本电脑仅 1-3 分钟并重新打开时，运行状态仍然为 RUNNING 并可以继续执行。
    """
    session = AsyncMock()
    # `````` 长睡眠（> 15 分钟截止）或连接中断触发延迟重合。 当用户在 15 分钟以上不活动后唤醒笔记本电脑或打开 UI 时，下次读取端点会将运行恢复为中断状态并带有审计元数据。 ``````
    short_sleep_time = datetime.now(UTC) - timedelta(minutes=2)
    run = _make_run(status=RunStatus.RUNNING, updated_at=short_sleep_time)

    did_reconcile = await _reconcile_lazy_interrupted_run(session, run)

    assert did_reconcile is False
    assert run.status == RunStatus.RUNNING
    assert run.completed_at is None
    session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_long_sleep_over_15m_transitions_to_interrupted() -> None:
    """长休眠（>15分钟切点）或连接断开触发延迟重合校正。

    当用户在15分钟以上不活动后唤醒笔记本电脑或打开 UI 时，
    下次读取端点将运行状态校正为带有审计元数据的 INTERRUPTED 状态。
    """
    session = AsyncMock()
    session.add = MagicMock()
    # ``````长期睡眠（> 15分钟切点）或断开连接会触发懒加载重合。 当用户在15分钟以上无活动后唤醒笔记本电脑或打开 UI 时，下一次读取端点将运行状态重合为中断状态并带有审计元数据。``````
    last_active = datetime.now(UTC) - timedelta(minutes=20)
    started = datetime.now(UTC) - timedelta(minutes=25)
    run = _make_run(status=RunStatus.RUNNING, started_at=started, updated_at=last_active)

    did_reconcile = await _reconcile_lazy_interrupted_run(session, run)

    assert did_reconcile is True
    assert run.status == RunStatus.INTERRUPTED
    assert run.completed_at == last_active
    assert run.duration_ms == int((last_active - started).total_seconds() * 1000)
    assert "15m of inactivity" in (run.metadata_json or {}).get("reconciliation", "")
    session.commit.assert_called_once()


@pytest.mark.asyncio
async def test_step_activity_within_15m_prevents_false_interruption() -> None:
    """最近完成的步骤即使 run.updated_at 已过时也能保持运行。"""
    session = AsyncMock()
    run = _make_run(
        status=RunStatus.RUNNING,
        updated_at=datetime.now(UTC) - timedelta(minutes=20),
    )
    # 步骤3分钟前已完成
    step = RunStep()
    step.created_at = datetime.now(UTC) - timedelta(minutes=5)
    step.started_at = datetime.now(UTC) - timedelta(minutes=4)
    step.completed_at = datetime.now(UTC) - timedelta(minutes=3)

    did_reconcile = await _reconcile_lazy_interrupted_run(session, run, steps=[step])

    assert did_reconcile is False
    assert run.status == RunStatus.RUNNING


@pytest.mark.asyncio
async def test_terminal_run_is_never_reconciled() -> None:
    """已完成的运行（PASS、FAIL、CANCELLED）从未通过懒加载的校正进行修改。"""
    session = AsyncMock()
    old_time = datetime.now(UTC) - timedelta(hours=2)
    run = _make_run(status=RunStatus.PASS, updated_at=old_time)

    did_reconcile = await _reconcile_lazy_interrupted_run(session, run)

    assert did_reconcile is False
    assert run.status == RunStatus.PASS
    session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_step_activity_queried_from_db_prevents_false_interruption_when_steps_none() -> None:
    """当 list_runs 调用 reconciliation 且 steps=None 时，最近的 DB 步骤会保持运行状态 RUNNING。"""
    session = AsyncMock()
    run = _make_run(
        status=RunStatus.RUNNING,
        updated_at=datetime.now(UTC) - timedelta(minutes=20),
    )
    # 模拟2分钟前完成的步骤的假数据库标量返回
    session.scalar.return_value = datetime.now(UTC) - timedelta(minutes=2)

    did_reconcile = await _reconcile_lazy_interrupted_run(session, run, steps=None)

    assert did_reconcile is False
    assert run.status == RunStatus.RUNNING
    session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_queued_run_is_never_interrupted() -> None:
    """排队等待超过 15 分钟的运行永远不会被标记为中断状态 INTERRUPTED。"""
    session = AsyncMock()
    old_time = datetime.now(UTC) - timedelta(minutes=30)
    run = _make_run(status=RunStatus.QUEUED, created_at=old_time, updated_at=old_time)

    did_reconcile = await _reconcile_lazy_interrupted_run(session, run)

    assert did_reconcile is False
    assert run.status == RunStatus.QUEUED
    session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_lazy_reconciliation_writes_audit_log() -> None:
    """校正为中断状态会记录一条审计日志条目，参见 CLAUDE.md §2.2。"""
    from unittest.mock import patch

    session = AsyncMock()
    last_active = datetime.now(UTC) - timedelta(minutes=20)
    run = _make_run(status=RunStatus.RUNNING, updated_at=last_active)
    run.workspace_id = "ws-audit-test"

    with patch("divine_api.routers.runs.write_audit", new_callable=AsyncMock) as mock_audit:
        did_reconcile = await _reconcile_lazy_interrupted_run(session, run)

        assert did_reconcile is True
        mock_audit.assert_called_once()
        assert mock_audit.call_args.kwargs["action"] == "run.interrupted"
        assert mock_audit.call_args.kwargs["resource_id"] == run.id
        assert mock_audit.call_args.kwargs["workspace_id"] == "ws-audit-test"
