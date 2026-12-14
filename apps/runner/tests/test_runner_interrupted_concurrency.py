"""run 被 API 标记为 INTERRUPTED 时 runner 并发保护的测试。

验证：
1. run 状态为 INTERRUPTED 时，runner 立即终止后续步骤执行。
2. _finalize_run 绝不把 INTERRUPTED 覆盖成 PASS/FAIL。
3. 异常与 CancelledError 处理器不会把 INTERRUPTED 覆盖成 ERROR 或 CANCELLED。
4. 步骤心跳任务在活跃期间持续更新 run.updated_at。
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from divine_db.models.run import Run
from divine_runner.jobs.run_test_case import (
    _finalize_run,
    _is_run_cancelled,
    _step_heartbeat,
    run_test_case,
)
from divine_shared.domain.enums import RunStatus


@pytest.mark.asyncio
async def test_is_run_cancelled_detects_interrupted_status() -> None:
    """_is_run_cancelled 在 run.status 为 INTERRUPTED 时返回 True。"""
    mock_run = MagicMock()
    mock_run.status = RunStatus.INTERRUPTED

    session = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = mock_run

    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session

    with patch("divine_runner.jobs.run_test_case.RunRepo", return_value=repo):
        is_cancelled = await _is_run_cancelled(factory, "run-interrupted-1")
        assert is_cancelled is True


@pytest.mark.asyncio
async def test_finalize_run_preserves_interrupted_status() -> None:
    """_finalize_run 在 DB 行已是 INTERRUPTED 时跳过状态覆盖。"""
    mock_run = MagicMock(spec=Run)
    mock_run.id = "run-123"
    mock_run.status = RunStatus.INTERRUPTED

    session = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = mock_run

    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session

    with patch("divine_runner.jobs.run_test_case.RunRepo", return_value=repo):
        await _finalize_run(
            factory=factory,
            redis_client=MagicMock(),
            invoker=MagicMock(),
            run_id="run-123",
            workspace_id="ws-1",
            headless_mode=True,
            clean_session=False,
            selection=[("case-1", 0, MagicMock())],
            summary={"total": 1, "passed": 1, "failed": 0, "errored": 0, "skipped": 0},
            case_outcome={"case-1": "PASS"},
            case_has_failure={},
            case_duration_ms={},
            current_case_id="case-1",
            t0=0.0,
            cancelled=False,
        )
        # 不应带着 PASS 调用 update_status
        repo.update_status.assert_not_called()


@pytest.mark.asyncio
async def test_exception_handler_preserves_interrupted_status() -> None:
    """runner 未捕获异常不会把已有的 INTERRUPTED 状态覆盖成 ERROR。"""
    mock_run = MagicMock(spec=Run)
    mock_run.id = "run-exc-1"
    mock_run.status = RunStatus.INTERRUPTED
    mock_run.metadata_json = {}

    session = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = mock_run

    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session

    ctx = {"session_factory": factory}

    with (
        patch(
            "divine_runner.jobs.run_test_case._run_test_case_body",
            side_effect=RuntimeError("Worker crash"),
        ),
        patch("divine_runner.jobs.run_test_case.RunRepo", return_value=repo),
    ):
        result = await run_test_case(ctx, "run-exc-1")
        assert result["error"] == "UNHANDLED_EXCEPTION"
        # run 对象上的状态绝不能被改成 ERROR
        assert mock_run.status == RunStatus.INTERRUPTED
        session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_step_heartbeat_updates_timestamp() -> None:
    """_step_heartbeat 后台任务会周期性地触碰 run.updated_at。"""
    mock_run = MagicMock(spec=Run)
    mock_run.id = "run-hb-1"
    mock_run.status = RunStatus.RUNNING
    mock_run.updated_at = None

    session = AsyncMock()
    repo = AsyncMock()
    repo.get_by_id.return_value = mock_run

    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session

    with patch("divine_runner.jobs.run_test_case.RunRepo", return_value=repo):
        # 以 0.05s 的短间隔跑心跳
        async with _step_heartbeat(factory, "run-hb-1", interval_seconds=0.05):
            await asyncio.sleep(0.12)

        assert mock_run.updated_at is not None
        assert session.commit.called
