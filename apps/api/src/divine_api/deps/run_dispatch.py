"""执行触发的接缝：``server`` 模式入队到 ARQ/Redis，``local`` 模式空操作。

本地模式下调用方已把执行记录以 QUEUED 持久化；本地监督进程（:mod:`divine_runner.local_supervisor`，由 ``divine up`` 另起的进程）轮询并执行它。API 从不导入 runner 包——:mod:`divine_api.deps.arq` 里的边界得以保持。

server 模式下返回 ARQ 任务 id 字符串（便于调用方经 ``RunService.attach_arq_job_id`` 持久化），local 模式返回 ``None``。
"""

from __future__ import annotations

from typing import Protocol


class _Enqueuer(Protocol):
    async def enqueue_job(
        self, name: str, /, *args: object, _queue_name: str | None = None
    ) -> object: ...


async def dispatch_run(
    *,
    mode: str,
    arq: _Enqueuer | None,
    run_id: str,
    queue_name: str,
) -> str | None:
    """server 模式下把执行入队；local 模式下空操作。

    入队成功时返回 ARQ 任务 id，否则返回 ``None``（本地模式，或 ARQ 对重复任务返回 ``None``）。
    """
    if mode == "local":
        return None  # ponytail: 由监督进程消费 QUEUED 执行，此处无需入队
    if arq is None:
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Background queue is unavailable in server mode",
        )
    job = await arq.enqueue_job("run_test_case", run_id, _queue_name=queue_name)
    if job is None:
        return None
    job_id = getattr(job, "job_id", None)
    return job_id if isinstance(job_id, str) else None
