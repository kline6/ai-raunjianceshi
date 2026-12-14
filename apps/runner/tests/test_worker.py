"""ARQ worker 脚手架的测试。

三个切片：
* ``WorkerSettings`` 形状 —— ARQ 把它当类读取，所以注册的字段
  必须存在、类型正确，并与 :class:`RunnerSettings` 对齐。
* ``run_test_case`` 占位实现 —— 返回 Task-10 已文档化的形状，于是
  Task 11 的替换有一个可供打破的契约测试。
* 集成冒烟 —— 基于 fakeredis 的入队 → arq.worker.Worker 取到任务 →
  返回占位结果，证明 worker 真的在消费
  ``divine:runs`` 队列。
"""

from __future__ import annotations

import asyncio
import sys

import pytest
from arq.connections import RedisSettings
from arq.worker import Worker
from divine_runner.jobs.dispatch_webhook import dispatch_webhook
from divine_runner.jobs.export_workspace import export_workspace
from divine_runner.jobs.file_external_issue import file_external_issue
from divine_runner.jobs.rotate_audit_logs import restore_audit_logs, rotate_audit_logs
from divine_runner.jobs.run_test_case import run_test_case
from divine_runner.jobs.send_slack_notification import send_slack_notification
from divine_runner.jobs.workspace_cleanup import workspace_cleanup
from divine_runner.settings import RunnerSettings
from divine_runner.worker import WorkerSettings, shutdown, startup


class _FakeArqPool:
    async def enqueue_job(self, name: str, *args: object, **kwargs: object) -> object:
        return None

    async def aclose(self) -> None:
        return None


def test_worker_settings_class_attributes() -> None:
    """对 ARQ 会读取的类属性做一遍合理性检查。"""
    assert WorkerSettings.queue_name == "divine:runs"
    assert WorkerSettings.max_jobs == RunnerSettings().max_jobs_concurrent
    assert WorkerSettings.job_timeout == RunnerSettings().job_timeout_seconds
    assert WorkerSettings.keep_result == RunnerSettings().keep_result_seconds


def test_worker_functions_registry() -> None:
    """ARQ 注册的任务列表与 WorkerSettings 保持一致。"""
    assert WorkerSettings.functions == [
        run_test_case,
        send_slack_notification,
        file_external_issue,
        workspace_cleanup,
        dispatch_webhook,
        rotate_audit_logs,
        restore_audit_logs,
        export_workspace,
    ]


def test_worker_redis_settings_dsn() -> None:
    """接好的 RedisSettings 应能原样往返默认 DSN。"""
    expected = RedisSettings.from_dsn(RunnerSettings().redis_url)
    assert WorkerSettings.redis_settings.host == expected.host
    assert WorkerSettings.redis_settings.port == expected.port
    assert WorkerSettings.redis_settings.database == expected.database


@pytest.mark.asyncio
async def test_run_test_case_rejects_bare_ctx() -> None:
    """真正的 orchestrator（M1c Task 12）在 ARQ 没有填上必需的
    ``session_factory`` / ``invoker`` / ``registry`` 键时报告结构化错误 ——
    worker 依然把消息排空，而不是把循环搞崩。"""
    ctx: dict[str, object] = {"job_id": "j-1"}
    result = await run_test_case(ctx, "r-123")
    assert isinstance(result, dict)
    assert result.get("error") == "RUNNER_CTX_INVALID"
    assert result.get("field") == "session_factory"


@pytest.mark.asyncio
async def test_startup_populates_ctx(monkeypatch: pytest.MonkeyPatch) -> None:
    """``startup`` 必须填好文档化的 ``ctx`` 键。

    我们把 engine 指向一个无害的 sqlite-async URL，于是测试从不打开
    Postgres 连接 —— engine 是惰性的，``create_async_engine`` 只
    构造 URL/方言，不会真的拨号。
    """
    monkeypatch.setenv("DIVINE_RUNNER_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    monkeypatch.setenv("DIVINE_RUNNER_REDIS_URL", "redis://localhost:6379/15")

    async def _fake_create_pool(*_args: object, **_kwargs: object) -> _FakeArqPool:
        return _FakeArqPool()

    monkeypatch.setattr("divine_runner.worker.create_pool", _fake_create_pool)
    ctx: dict[str, object] = {}
    await startup(ctx)
    try:
        assert "settings" in ctx
        assert "engine" in ctx
        assert "session_factory" in ctx
        assert "redis" in ctx
        assert "registry" in ctx
        assert "pool" in ctx
        assert "invoker" in ctx
        # M1d-10 —— 启动时接好缺陷自动归集器及其 ARQ 池。
        assert "arq_pool" in ctx
        assert "defect_auto_filer" in ctx
        assert hasattr(ctx["defect_auto_filer"], "file_for_failed_step")
        settings = ctx["settings"]
        assert isinstance(settings, RunnerSettings)
        assert settings.database_url == "sqlite+aiosqlite:///:memory:"
    finally:
        await shutdown(ctx)


@pytest.mark.asyncio
async def test_enqueue_and_run_smoke(monkeypatch: pytest.MonkeyPatch) -> None:
    """端到端：往 fakeredis 入队 ``run_test_case``，让 ARQ 的
    :class:`Worker` 把它排空。以此证明接线（队列名 + 函数名 +
    结果形状）是一致的 —— 换成真实 broker 后从 ARQ 的角度
    完全一样。

    我们用 fakeredis 的异步连接池支撑 ARQ 的 ``ArqRedis``，于是
    入队路径与 worker 共用同一个内存 broker。
    """
    pytest.importorskip("fakeredis")
    from arq.connections import ArqRedis
    from fakeredis import FakeAsyncRedisConnection, FakeServer
    from redis.asyncio.connection import ConnectionPool

    # 单个共享的底层 server —— 入队用的 ArqRedis 与 Worker 的连接池
    # 必须命中同一份 Redis 状态，否则任务会被入队到一个与 worker
    # 排空的不同的「broker」里。``FakeServer`` 是内存存储；
    # redis-py 形状的 ``ConnectionPool`` 把它接成 ArqRedis 本就
    # 期待的那种池类型。
    server = FakeServer(version=(7,))
    pool = ConnectionPool(connection_class=FakeAsyncRedisConnection, server=server)
    arq_pool = ArqRedis(pool_or_conn=pool)

    # ``arq.worker.Worker.main`` 在排空队列之前会调 ``log_redis_info``
    #（一次 ``pipeline().INFO`` 往返）。fakeredis 没实现 INFO 命令，
    # 所以冒烟测试里我们把它换成 no-op。补丁必须打到导入进
    # ``arq.worker`` 的那个符号（Python 在导入期绑定），而不是
    # ``arq.connections`` 里的源。
    async def _noop_log_redis_info(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr("arq.worker.log_redis_info", _noop_log_redis_info)

    job = await arq_pool.enqueue_job(
        "run_test_case", "r-smoke", _queue_name=WorkerSettings.queue_name
    )
    assert job is not None

    # 构造一个绑定到同一 ArqRedis 的 worker，让入队与排空共享状态。
    worker = Worker(
        # ARQ 把 ``functions`` 标注为 ``Sequence[Function | WorkerCoroutine]``
        # —— 裸的 ``async def`` 可调用对象满足运行时契约，但
        # mypy 无法这样收窄类属性，除非 ARQ 侧
        # 修掉它的 stub。
        functions=WorkerSettings.functions,  # type: ignore[arg-type]
        redis_pool=arq_pool,
        queue_name=WorkerSettings.queue_name,
        max_jobs=1,
        burst=True,
        poll_delay=0.0,
        # ARQ handles unsupported event-loop signals on Windows in its default
        # branch. Its manual close path instead requires POSIX-only SIGUSR1.
        handle_signals=sys.platform == "win32",
        health_check_interval=3600,
    )
    try:
        # ``burst=True`` 让 Worker.main() 在队列排空后立刻退出。
        await asyncio.wait_for(worker.main(), timeout=5.0)
    finally:
        await worker.close()

    result = await job.result(timeout=2.0)
    # 换成 Task 12 的 orchestrator 之后，这个 worker 的 ``ctx`` 是空的
    #（冒烟测试里的 Worker.__init__ 绕过了 ``WorkerSettings.on_startup``）
    # 于是任务报告结构化的 RUNNER_CTX_INVALID 错误，而不是
    # 崩掉。这个形状证明入队 → 排空 → 结果这条链路仍然通。
    assert isinstance(result, dict)
    assert result.get("error") == "RUNNER_CTX_INVALID"
    assert result.get("field") == "session_factory"

    await arq_pool.aclose()
