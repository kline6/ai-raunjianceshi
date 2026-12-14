"""原生 ARQ 入口的 broker 暂断回归。不使用运行中的 Redis。"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from arq.worker import Worker
from divine_runner import __main__ as entry
from redis.exceptions import AuthenticationError, AuthorizationError, ResponseError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError


@pytest_asyncio.fixture
async def native_worker(monkeypatch: pytest.MonkeyPatch) -> Worker:
    """经真实入口构造 worker。不接管测试进程信号或打开网络连接。"""
    workers: list[Worker] = []
    monkeypatch.setattr(Worker, "_add_signal_handler", lambda *_: None)
    monkeypatch.setattr(Worker, "run", lambda worker: workers.append(worker))
    entry.main()
    worker = workers[0]
    worker._pool = AsyncMock()
    worker.cron_jobs = []
    worker.on_startup = AsyncMock()
    worker.on_shutdown = AsyncMock()
    return worker


@pytest.mark.asyncio
async def test_native_queue_recovers_without_startup_or_reenqueue(
    native_worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    pauses = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pauses)
    pool = native_worker.pool
    pool.zrangebyscore.side_effect = [
        RedisConnectionError("disconnected"),
        RedisTimeoutError("timeout"),
        [],
    ]
    await native_worker._poll_iteration()
    assert [c.args[0] for c in pauses.await_args_list] == [0.5, 1.0]
    assert pool.zrangebyscore.await_count == 3
    pool.enqueue_job.assert_not_awaited()
    native_worker.on_startup.assert_not_awaited()
    native_worker.on_shutdown.assert_not_awaited()


@pytest.mark.asyncio
async def test_persistent_outage_exhausts_bounded_backoff(
    native_worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    pauses = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pauses)
    native_worker.pool.zrangebyscore.side_effect = RedisConnectionError("down")
    with pytest.raises(RedisConnectionError, match="down"):
        await native_worker._poll_iteration()
    delays = [c.args[0] for c in pauses.await_args_list]
    assert 5 <= sum(delays) <= 60
    assert 0 < max(delays) <= 8


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [AuthenticationError, AuthorizationError, ResponseError])
async def test_nontransient_redis_errors_fail_immediately(
    native_worker: Worker, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    pauses = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pauses)
    native_worker.pool.zrangebyscore.side_effect = error("invalid")
    with pytest.raises(error):
        await native_worker._poll_iteration()
    pauses.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancel_during_reconnect_closes_without_broker(
    native_worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = native_worker.pool
    pool.zrangebyscore.side_effect = RedisConnectionError("offline")
    pool.delete.side_effect = RedisConnectionError("offline")
    monkeypatch.setattr(asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await native_worker._poll_iteration()
    await native_worker.close()
    native_worker.on_shutdown.assert_awaited_once_with(native_worker.ctx)
    pool.aclose.assert_awaited_once()
    pool.enqueue_job.assert_not_awaited()


@pytest.mark.asyncio
async def test_do_not_repeat_partial_job_claim(
    native_worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """抢占阶段的状态未知时不能再发相同任务。"""
    # 已完成的旧任务可能仍在 ARQ.tasks 中。它不是尚未建好任务的新租约。
    previous = asyncio.create_task(asyncio.sleep(0))
    await previous
    native_worker.tasks["finished"] = previous
    pauses = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pauses)
    native_worker.pool.zrangebyscore.return_value = [b"job-one"]

    async def interrupted_claim(_ids: list[bytes]) -> None:
        native_worker.job_counter += 1
        raise RedisConnectionError("claim")

    monkeypatch.setattr(native_worker, "start_jobs", interrupted_claim)
    with pytest.raises(RedisConnectionError, match="claim"):
        await native_worker._poll_iteration()
    pauses.assert_not_awaited()
    native_worker.pool.zrangebyscore.assert_awaited_once()
