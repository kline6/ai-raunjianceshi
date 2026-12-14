"""Divine 执行器的 ARQ :class:`WorkerSettings`。

启动时创建共享的 MCP 注册表 + 连接池、异步 SQLAlchemy engine 与一个 Redis
客户端；关闭时干净地拆掉它们。占位的
:func:`divine_runner.jobs.run_test_case.run_test_case` 任务在 Task 10 交付 ——
真正的执行器在 Task 11 落地。

类型忽略说明（刻意收窄范围，见根 ``pyproject.toml`` 中针对
``divine_runner.worker`` 的 mypy 覆盖）：

* ARQ 的 :class:`arq.typing.WorkerSettingsBase` 把 ``on_startup`` /
  ``on_shutdown`` 声明为 :class:`arq.typing.StartupShutdown`，一个按
  ``dict[Any, Any]`` 打类型的 Protocol。CLAUDE.md 禁止 ``Any``，因此这里的
  生命周期钩子改用 ``dict[str, object]``。把它们赋给 ARQ 的槽位
  会产生 Protocol 形状不匹配，而 ARQ 在运行期容忍这一点
  （``await on_startup(ctx)`` 传入真正的 ``dict[str, Any]`` 时，无论
  参数类型标注是什么都能工作）。
* :func:`redis.asyncio.from_url` 在我们随附的 redis-py 异步 stub 里没有类型，
  因此调用处是我们唯一消掉 ``no-untyped-call`` 的地方。
"""

from __future__ import annotations

import structlog
from arq import cron
from arq.connections import ArqRedis, RedisSettings, create_pool
from redis import asyncio as redis_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from divine_mcp.invoker import McpInvoker, build_llm_ready_guard
from divine_mcp.bundled.postgres import close_all_pools
from divine_mcp.pool import McpPool
from divine_mcp.registry import McpRegistry
from divine_mcp.workspace_cap import WorkspacePoolCap

from divine_runner.deps import build_defect_auto_filer
from divine_runner.jobs.dispatch_webhook import dispatch_webhook
from divine_runner.jobs.export_workspace import export_workspace
from divine_runner.jobs.file_external_issue import file_external_issue
from divine_runner.jobs.rotate_audit_logs import restore_audit_logs, rotate_audit_logs
from divine_runner.jobs.run_test_case import run_test_case
from divine_runner.jobs.send_slack_notification import send_slack_notification
from divine_runner.jobs.workspace_cleanup import workspace_cleanup
from divine_runner.observability import setup_observability
from divine_runner.settings import RunnerSettings, get_settings

log = structlog.get_logger(__name__)


async def startup(ctx: dict[str, object]) -> None:
    """把 engine、session 工厂、redis、注册表、连接池塞进 ``ctx``。

    启动时从 :class:`RunnerSettings` 解析，使同一个进程可以通过环境变量
    指向不同的 broker / 数据库，而无需改代码。
    """
    setup_observability()
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    redis_client = redis_asyncio.from_url(  # type: ignore[no-untyped-call]
        settings.redis_url,
        decode_responses=False,
    )
    registry = McpRegistry()
    pool = McpPool(
        queue_timeout_seconds=settings.mcp_queue_timeout_seconds,
        workspace_cap=settings.mcp_max_sessions_per_workspace,
    )
    # Task 21：服务商连接池之上还有一层公平队列上限。这个上限
    # 通过 asyncio.Condition（FIFO）串行化等待者，使同一工作区内跨服务商
    # 的突发流量无法冲破配置的上限。``queue_timeout``
    # 会归一到上限对象上，使 invoker 只读一个事实来源。
    workspace_cap = WorkspacePoolCap(
        max_per_workspace=settings.mcp_max_sessions_per_workspace,
        queue_timeout_seconds=settings.mcp_queue_timeout_seconds,
    )
    # 目前 health=None —— Task 21 会接上实时的 HealthMonitor，
    # 供 invoker 查询以跳过 DOWN 的服务商。在那之前，所有可路由的
    # 服务商都视为健康。
    invoker = McpInvoker(
        registry=registry,
        pool=pool,
        health=None,
        redis_client=redis_client,
        audit_session_factory=session_factory,
        workspace_cap=workspace_cap,
        # 执行层门禁：工作区未连接并校验 LLM 之前，
        # 不派发任何 MCP 工具调用（每次调用都会重新检查）。
        llm_ready_guard=build_llm_ready_guard(session_factory),
    )
    # M1d-10 缺陷自动归集器用来入队下游任务的 ARQ 连接池：
    # ``send_slack_notification``（M1d-15）与 ``file_external_issue``（M1d-10）
    # 任务。它复用执行器已打开的同一个 redis URL，
    # 避免 broker 连接数翻倍。
    arq_pool: ArqRedis = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    # M1d-10 缺陷自动归集器。在这里接线，使编排器能从
    # ``ctx`` 上取到它，而无需为每个任务构造一次 API 服务。这个归集器是
    # 进程级单例（正则表是模块级常量；每次调用独有的
    # 状态只是它自己开的短生命周期 session）。
    # ARQ 的 ``ArqRedis.enqueue_job`` 按 ``*args: Any, **kwargs:
    # Any`` 打类型（且用的是 ``function:`` 而不是 ``name:``）；我们的协议
    # 接口刻意收得更紧以保证安全。这个结构化 cast 是
    # 安全的 —— 自动归集器只调 ``enqueue_job("send_slack_notification",
    # integration_id=..., defect_id=...)``，这是合法的 ArqRedis 调用。
    auto_filer = build_defect_auto_filer(
        session_factory=session_factory,
        publisher=redis_client,
        arq_pool=arq_pool,  # type: ignore[arg-type]
    )
    ctx["settings"] = settings
    ctx["engine"] = engine
    ctx["session_factory"] = session_factory
    ctx["redis"] = redis_client
    ctx["registry"] = registry
    ctx["pool"] = pool
    ctx["workspace_cap"] = workspace_cap
    ctx["invoker"] = invoker
    ctx["arq_pool"] = arq_pool
    ctx["defect_auto_filer"] = auto_filer
    # 收尾处理上一任 worker 进程遗留的孤儿在途 run
    try:
        from divine_db.repositories.runs import RunRepo

        async with session_factory() as session:
            reconciled = await RunRepo(session).reconcile_interrupted_runs()
            if reconciled:
                await session.commit()
    except Exception as exc:
        log.warning("runner.startup.reconcile_failed", error=str(exc))

    log.info(
        "runner.started",
        concurrency=settings.max_jobs_concurrent,
        max_retries=settings.max_retries,
        job_timeout_seconds=settings.job_timeout_seconds,
        mcp_workspace_cap=settings.mcp_max_sessions_per_workspace,
        mcp_queue_timeout=settings.mcp_queue_timeout_seconds,
        queue=settings.queue_name,
    )


async def shutdown(ctx: dict[str, object]) -> None:
    """按相反顺序释放 ctx 资源：连接池 → redis → engine。

    每次查找都做防御性判断，使一个只填了一半的 ctx（启动中途
    抛异常）仍能释放已经进去的那些资源。
    """
    pool = ctx.get("pool")
    if isinstance(pool, McpPool):
        await pool.shutdown()
    await close_all_pools()
    arq_pool = ctx.get("arq_pool")
    if isinstance(arq_pool, ArqRedis):
        await arq_pool.aclose()
    redis_client = ctx.get("redis")
    if isinstance(redis_client, redis_asyncio.Redis):
        await redis_client.aclose()
    engine = ctx.get("engine")
    # 延迟导入可让 engine 类型不出现在模块级立即导入中，方便
    # 那些未安装 SQLAlchemy 就加载 divine_runner.worker 的工具。
    from sqlalchemy.ext.asyncio import AsyncEngine

    if isinstance(engine, AsyncEngine):
        await engine.dispose()
    log.info("runner.stopped")


# ``RunnerSettings()`` 在类定义时解析一次，使 ARQ CLI
# （它读的是类属性而非实例属性）能拿到从环境变量解析出的
# 值，而无需我们子类化并重写 ``__init_subclass__``。
# 代价是：在进程内改动环境变量后重新导入本模块
# 不会重新解析 —— 生产进程只导入一次，测试代码则走
# ``startup`` 钩子（它会再调一次 ``get_settings()``）来做
# 环境变量驱动的断言。
_settings = RunnerSettings()


class WorkerSettings:
    """供 :func:`arq.worker.run_worker` 消费的 ARQ worker 设置。

    按 arq 惯例用类属性（而非实例属性）—— ARQ CLI 会直接内省
    ``WorkerSettings.__dict__``。
    """

    # ARQ 把 ``functions`` 当作类属性读取。由执行器拥有的任务：
    # - ``run_test_case``（M1c）—— 标准的 run 执行器
    # - ``send_slack_notification``（M1d-15）—— 带独立重试的出站 Slack
    # - ``file_external_issue``（M1d-10）—— 缺陷自动归集器
    # - ``workspace_cleanup``（M1d-28）—— 异步工作区拆除任务
    functions = [  # noqa: RUF012 —— ARQ 把这里当作类属性读取
        run_test_case,
        send_slack_notification,
        file_external_issue,
        workspace_cleanup,
        dispatch_webhook,
        rotate_audit_logs,
        restore_audit_logs,
        export_workspace,
    ]
    # 定时任务。``rotate_audit_logs``（M4-32）每天 03:00 运行，把
    # 超出保留窗口的审计行搬到 MinIO 冷存储。
    cron_jobs = [  # noqa: RUF012 —— ARQ 把这里当作类属性读取
        cron(rotate_audit_logs, hour=3, minute=0),
    ]
    queue_name: str = "divine:runs"
    max_jobs: int = _settings.max_jobs_concurrent
    max_tries: int = _settings.max_retries + 1
    job_timeout: int = _settings.job_timeout_seconds
    keep_result: int = _settings.keep_result_seconds
    redis_settings: RedisSettings = RedisSettings.from_dsn(_settings.redis_url)
    on_startup = startup  # type: ignore[assignment]
    on_shutdown = shutdown  # type: ignore[assignment]
