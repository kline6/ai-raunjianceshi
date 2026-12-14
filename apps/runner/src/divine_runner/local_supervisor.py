"""LOCAL 模式运行监督器 —— 无 Redis、无 ARQ。

`divine up` 会把它和 API 一起拉起。它轮询数据库, 找出本地分派器
(见 api 的 ``run_dispatch``)遗留在 ``QUEUED`` 状态的 run, 并通过
:func:`run_test_case` 逐个在进程内执行。

ponytail: 单并发轮询循环; 若吞吐量真的成为问题, 升级路径是 ARQ worker
(服务端模式)。刻意保持最笨的实现。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import structlog
from divine_db.models.run import Run
from divine_mcp.bundled.postgres import close_all_pools
from divine_mcp.pool import McpPool
from divine_shared.domain.enums import RunStatus
from sqlalchemy import select

from divine_runner.jobs.run_test_case import run_test_case
from divine_runner.local_ctx import build_local_ctx

if TYPE_CHECKING:
    import io

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger(__name__)

_POLL_INTERVAL_SECONDS = 1.0


def _acquire_supervisor_lock(timeout_seconds: float = 3.0) -> io.TextIOWrapper | None:
    """为本地监督器获取单实例咨询锁。

    会短暂重试, 以便优雅地处理重启场景 —— 此时上一任监督器
    进程仍在刷新并释放它的文件锁。
    """
    data_dir = os.environ.get("DIVINE_DATA_DIR")
    if data_dir:
        lock_dir = Path(data_dir)
    elif "DIVINE_ARTIFACTS_DIR" in os.environ:
        lock_dir = Path(os.environ["DIVINE_ARTIFACTS_DIR"]).parent
    else:
        lock_dir = Path.cwd() / ".divine"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_file = lock_dir / "supervisor.lock"

    deadline = time.monotonic() + timeout_seconds
    while True:
        f = None
        try:
            f = open(lock_file, "a+", encoding="utf-8")  # noqa: SIM115
            if sys.platform == "win32":
                import msvcrt

                # Lock the same byte even when append mode opens at EOF.
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            f.seek(0)
            f.truncate()
            f.write(f"{os.getpid()}\n")
            f.flush()
            return f
        except (BlockingIOError, OSError):
            if f is not None:
                with contextlib.suppress(OSError):
                    f.close()
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.2)


async def _reconcile_zombie_runs(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """收尾处理上一次监督器进程崩溃后遗留为 RUNNING 的 run。"""
    try:
        async with session_factory() as session:
            rows = await session.execute(select(Run).where(Run.status == RunStatus.RUNNING))
            zombies = rows.scalars().all()
            if zombies:
                now = datetime.now(UTC)
                for z in zombies:
                    z.status = RunStatus.INTERRUPTED
                    z.completed_at = now
                    if z.started_at is not None:
                        started = (
                            z.started_at
                            if z.started_at.tzinfo is not None
                            else z.started_at.replace(tzinfo=UTC)
                        )
                        z.duration_ms = max(0, int((now - started).total_seconds() * 1000))
                    meta = dict(z.metadata_json or {})
                    meta["reconciliation"] = "Supervisor restarted while run was in progress"
                    z.metadata_json = meta
                    log.warning("supervisor.zombie_run_reconciled", run_id=z.id)
                await session.commit()
    except Exception:
        log.warning("supervisor.zombie_reconciliation_failed", exc_info=True)


async def _next_queued_run_ids(session_factory: async_sessionmaker[AsyncSession]) -> list[str]:
    async with session_factory() as session:
        rows = await session.execute(
            select(Run.id).where(Run.status == RunStatus.QUEUED).order_by(Run.created_at.asc())
        )
        return [str(r) for r in rows.scalars().all()]


async def drain_once(ctx: dict[str, object]) -> None:
    """顺序地把当前所有处于 QUEUED 的 run 各执行一次。异常不外抛。"""
    factory: async_sessionmaker[AsyncSession] = ctx["session_factory"]  # type: ignore[assignment]
    try:
        run_ids = await _next_queued_run_ids(factory)
    except Exception:
        log.warning("supervisor.poll_error", exc_info=True)
        return
    for run_id in run_ids:
        try:
            await run_test_case(ctx, run_id)
        except (Exception, asyncio.CancelledError) as exc:
            log.error("supervisor.run_interrupted", run_id=run_id, exc_info=True)
            try:
                async with factory() as session:
                    run_row = await session.get(Run, run_id)
                    if run_row is not None and run_row.status == RunStatus.RUNNING:
                        now = datetime.now(UTC)
                        run_row.status = RunStatus.INTERRUPTED
                        run_row.completed_at = now
                        if run_row.started_at is not None:
                            started = (
                                run_row.started_at
                                if run_row.started_at.tzinfo is not None
                                else run_row.started_at.replace(tzinfo=UTC)
                            )
                            run_row.duration_ms = max(
                                0, int((now - started).total_seconds() * 1000)
                            )
                        meta = dict(run_row.metadata_json or {})
                        meta["reconciliation"] = (
                            "Supervisor stopped or task cancelled"
                            if isinstance(exc, asyncio.CancelledError)
                            else f"Supervisor error during run: {exc}"
                        )
                        run_row.metadata_json = meta
                        await session.commit()
            except Exception:
                log.warning("supervisor.reconcile_error_failed", run_id=run_id, exc_info=True)
            if isinstance(exc, asyncio.CancelledError):
                raise


async def serve() -> None:
    """启动 LOCAL 模式的轮询循环。

    绝不要在同一数据库上与 ARQ worker 并行运行 —— 两者都会消费
    QUEUED 的 run, 且没有抢占栅栏; 一个 run 可能被执行两次。
    """
    lock = _acquire_supervisor_lock()
    if lock is None:
        log.warning(
            "supervisor.already_running",
            message="Another supervisor instance is already running with file lock; exiting.",
        )
        return

    ready_token = os.environ.pop("DIVINE_SUPERVISOR_READY_TOKEN", "")
    try:
        import dotenv

        dotenv.load_dotenv()
    except ImportError as exc:
        log.debug("supervisor.dotenv_not_available", error=str(exc))

    ctx: dict[str, object] = {}
    try:
        await build_local_ctx(ctx)
        factory: async_sessionmaker[AsyncSession] = ctx["session_factory"]  # type: ignore[assignment]
        await _reconcile_zombie_runs(factory)
        # 启动时打一行日志, 让 .divine/logs/supervisor.log 能证明进程存活 —— 否则
        # 除非轮询/执行出错, 这个循环全程静默。
        log.info("supervisor.started", poll_interval_seconds=_POLL_INTERVAL_SECONDS)
        # A per-launch marker acknowledges initialization, not just process creation.
        if len(ready_token) == 32 and all(c in "0123456789abcdef" for c in ready_token):
            Path(lock.name).with_name(f"supervisor-{ready_token}.ready").touch(exist_ok=False)
        while True:
            await drain_once(ctx)
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)
    finally:
        try:
            pool = ctx.get("pool")
            if isinstance(pool, McpPool):
                await pool.shutdown()
            await close_all_pools()
            engine = ctx.get("engine")
            if engine is not None:
                await engine.dispose()  # type: ignore[attr-defined]
        finally:
            # Closing the descriptor releases both flock and Windows byte locks.
            lock.close()


if __name__ == "__main__":
    asyncio.run(serve())
