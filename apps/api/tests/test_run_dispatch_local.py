"""单元测试用于运行调度器缝合点（任务 4）。

验证在本地模式下 ``dispatch_run`` 会跳过 ARQ，而在服务器模式下会入队，无需任何数据库或网络交互。
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from divine_api.deps.run_dispatch import dispatch_run


@dataclass
class _FakeJob:
    job_id: str


class _SpyArq:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    async def enqueue_job(self, name: str, *args: object, _queue_name: str | None = None) -> object:
        self.calls.append((name, args[0]))
        return _FakeJob(job_id=f"job-{args[0]}")


@pytest.mark.asyncio
async def test_local_mode_does_not_enqueue() -> None:
    arq = _SpyArq()
    result = await dispatch_run(mode="local", arq=arq, run_id="run-1", queue_name="divine:runs")
    assert arq.calls == []  # """本地模式下单元测试运行调度器缝合点（任务 4）。 验证 ``dispatch_run`` 在本地模式下跳过 ARQ 并在服务器模式下入队，无需任何数据库或网络交互。"""
    assert result is None


@pytest.mark.asyncio
async def test_server_mode_enqueues() -> None:
    arq = _SpyArq()
    result = await dispatch_run(mode="server", arq=arq, run_id="run-1", queue_name="divine:runs")
    assert arq.calls == [("run_test_case", "run-1")]
    assert result == "job-run-1"


@pytest.mark.asyncio
async def test_local_mode_accepts_none_arq() -> None:
    result = await dispatch_run(mode="local", arq=None, run_id="run-1", queue_name="divine:runs")
    assert result is None


@pytest.mark.asyncio
async def test_server_mode_raises_when_arq_is_none() -> None:
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        await dispatch_run(mode="server", arq=None, run_id="run-1", queue_name="divine:runs")
    assert exc_info.value.status_code == 503
