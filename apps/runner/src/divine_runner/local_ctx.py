"""为 LOCAL 模式构造 ``run_test_case`` 所用的 ctx —— 无 Redis、无 ARQ。

它镜像 :func:`divine_runner.worker.startup` 中与 broker 无关的那一半：同样的
engine / session 工厂 / MCP 注册表 / 连接池 / invoker，但 redis 客户端
被替换为 :class:`divine_runner.null_publisher.NullPublisher`，ARQ
连接池被省略，缺陷自动归集器（它会入队下游 ARQ 任务）
也保持不设置。
"""

import os
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from divine_mcp.invoker import McpInvoker, build_llm_ready_guard
from divine_mcp.pool import McpPool
from divine_mcp.registry import McpRegistry
from divine_mcp.workspace_cap import WorkspacePoolCap

from divine_runner.null_publisher import NullPublisher
from divine_runner.observability import setup_observability
from divine_runner.settings import get_settings


async def build_local_ctx(ctx: dict[str, object]) -> None:
    """就地填充 ``ctx``，放入 ``run_test_case`` 所需的各个键。"""
    setup_observability()
    settings = get_settings()
    if not os.environ.get("DIVINE_ARTIFACTS_BACKEND") and not os.environ.get(
        "DIVINE_RUNNER_ARTIFACTS_BACKEND"
    ):
        settings.artifacts_backend = "local"
    data_dir = os.environ.get("DIVINE_DATA_DIR")
    if data_dir and not os.environ.get("DIVINE_ARTIFACTS_DIR"):
        settings.artifacts_dir = str(Path(data_dir) / "artifacts")
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    publisher = NullPublisher()
    registry = McpRegistry()
    pool = McpPool(
        queue_timeout_seconds=settings.mcp_queue_timeout_seconds,
        workspace_cap=settings.mcp_max_sessions_per_workspace,
    )
    workspace_cap = WorkspacePoolCap(
        max_per_workspace=settings.mcp_max_sessions_per_workspace,
        queue_timeout_seconds=settings.mcp_queue_timeout_seconds,
    )
    invoker = McpInvoker(
        registry=registry,
        pool=pool,
        health=None,
        redis_client=publisher,  # NullPublisher 对发布接口做鸭子类型适配
        audit_session_factory=session_factory,
        workspace_cap=workspace_cap,
        # 执行层门禁：工作区未连接并校验 LLM 之前，
        # 不派发任何 MCP 工具调用（每次调用都会重新检查）。
        llm_ready_guard=build_llm_ready_guard(session_factory),
    )
    ctx["settings"] = settings
    ctx["engine"] = engine
    ctx["session_factory"] = session_factory
    ctx["redis"] = publisher
    ctx["invoker"] = invoker
    ctx["pool"] = pool
    ctx["registry"] = registry
    ctx["defect_auto_filer"] = None
