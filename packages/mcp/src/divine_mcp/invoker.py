"""高层编排器，把池 + 路由 + 审计组合起来（M1c Task 9）。

:class:`McpInvoker` 是 runner（以及后来的 agent）用来执行一次
MCP 工具调用的唯一入口。它把想围绕着一次工具调用的每个关注点
折叠在一起：

* **路由** —— :func:`divine_mcp.routing.resolve_provider` 从
  ``(显式, 工作区覆盖, 默认映射)`` 中挑出服务商。
* **健康门禁** —— 接上 :class:`HealthMonitor` 后，invoker 拒绝向
  DOWN 超过自动禁用阈值的服务商分发；runner 随后可对备用服务商
  重试。
* **连接池** —— 会话经 :class:`McpPool` 租用，于是同一服务商上的
  并发步骤共享一小批长连接。
* **Redis 事件** —— ``mcp.tool.start`` 与 ``mcp.tool.end`` 发布在
  ``run:<run_id>`` 上，于是 M1c 的 WS 网关能把每步遥测扇出到
  实时 UI。不属于某次执行的调用（无 ``run_id``）跳过发布。
* **审计日志** —— 每次调用经 :func:`write_audit` 追加一行，带
  结果 + 耗时 + sha256 ``arg_hash``（我们对参数做哈希而不是
  原样存储，于是载荷里的密钥不会泄漏进 ``audit_logs``）。
* **OpenTelemetry** —— 每次调用一个 ``mcp.invoke`` span，带 provider、
  tool、workspace_id、run_id、step_id，于是分布式追踪能把一步
  缝合回发起它的请求。

失败处理：底层 :class:`McpSession` 抛出的 :class:`McpToolTimeout` /
:class:`McpToolFailed` 会被捕获、记录（事件 + 审计）并
原样重抛。runner 把它们翻译成 ``run_step`` 状态。

"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

import structlog
from opentelemetry import trace
from divine_db.audit import write_audit

from divine_mcp.errors import McpToolFailed, McpToolTimeout
from divine_mcp.routing import resolve_provider

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from contextlib import AbstractAsyncContextManager

    from redis.asyncio import Redis as AsyncRedis
    from divine_shared.domain.enums import TargetKind

    from divine_mcp.health import HealthMonitor
    from divine_mcp.models import McpProviderConfig, McpToolResult
    from divine_mcp.pool import McpPool
    from divine_mcp.registry import McpRegistry
    from divine_mcp.workspace_cap import WorkspacePoolCap


log = structlog.get_logger(__name__)
tracer = trace.get_tracer("divine.mcp.invoker")


class _Publisher(Protocol):
    """Redis 或 NullPublisher 应提供的最小发布面。"""

    async def publish(self, channel: str, message: str | bytes) -> int: ...


class NullPublisher:
    """本地模式与无 Redis 测试用的即插即用空发布/订阅。"""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    async def publish(self, channel: str, message: str | bytes) -> int:
        return 0

    async def incr(self, name: str) -> int:
        self._counts[name] = self._counts.get(name, 0) + 1
        return self._counts[name]


class _AuditSession(Protocol):
    """invoker 所依赖的 :class:`AsyncSession` 子集。

    声明为 Protocol，好让 invoker 的签名不沾 SQLAlchemy 细节 ——
    测试注入一个极小的记录桩，生产接线则传入真实的
    :class:`AsyncSession`。

    """

    def add(self, instance: object) -> None: ...

    async def commit(self) -> None: ...


class _AuditSessionFactory(Protocol):
    """返回异步上下文管理的审计会话的可调用对象。

    运行时匹配 ``async_sessionmaker[AsyncSession]``，且 ``__call__``
    返回支持 ``async with`` 的会话。内层值类型写作
    :class:`_AuditSession`（一个 Protocol）而不是具体的
    ``AsyncSession``，于是测试替身无需继承
    SQLAlchemy 即可满足契约。

    """

    def __call__(self) -> AbstractAsyncContextManager[_AuditSession]: ...


class LlmReadinessGuard(Protocol):
    """在分发前校验工作区 LLM 已连接并通过校验。

    工作区可以执行 MCP 工具时正常返回；不可以时抛出
    （通常是 :class:`McpToolFailed`）。实现放在调用方那边，
    因为就绪状态是关于工作区的数据库事实 —— 本模块提供
    参考的 DB 支撑构建器：:func:`build_llm_ready_guard`。

    """

    async def __call__(self, workspace_id: str) -> None: ...


def build_llm_ready_guard(
    session_factory: Callable[[], AbstractAsyncContextManager[object]],
) -> LlmReadinessGuard:
    """DB 支撑的就绪门禁工厂，由 runner 与 API 共用。

    有意在每次调用时重新读取生效的 ``LLMConfig``：中途被清除或
    失效的配置必须在下一次工具调用就生效，而不是等下一次连接池
    回收。不变量「LLM 未校验 => MCP 不可用」在
    执行层强制执行 —— 仍持有此前就绪工作区的池化会话的
    invoker 会拒绝分发。

抛出带稳定 ``LLM_NOT_READY`` 前缀的
    :class:`McpToolFailed`；步骤执行器把它原样呈现为
    步骤 / 执行错误。

    """
    from divine_db.repositories.llm_configs import LLMConfigRepo

    async def guard(workspace_id: str) -> None:
        async with session_factory() as session:
            config = await LLMConfigRepo(session).get_active(workspace_id)  # type: ignore[arg-type]
        if config is None or config.last_validated_at is None:
            raise McpToolFailed(
                "LLM_NOT_READY: connect and validate a workspace LLM before MCP execution"
            )

    return guard


@dataclass
class InvokeContext:
    """一次 MCP 工具调用携带的按调用归属信息。

    ``workspace_id`` 必填（多租户门禁）。``run_id`` / ``step_id``
    可选，因为 invoker 也在一次 Run 之外使用（例如生成期间的
    agent 工具调用）。``actor_user_id`` 是触发该调用的人或系统
    主体 —— 记录在审计行上。

    ``routing_overrides`` 是解析后的 ``workspace_capabilities``
    ``routing_overrides`` blob；调用方按工作区取一次并从这里
    串下去，于是 invoker 不沾数据库查询。

    """

    workspace_id: str
    target_kind: TargetKind
    run_id: str | None = None
    step_id: str | None = None
    actor_user_id: str | None = None
    routing_overrides: dict[str, object] | None = field(default=None)


class McpInvoker:
    """一次 MCP 工具调用的唯一入口。"""

    def __init__(
        self,
        *,
        registry: McpRegistry,
        pool: McpPool,
        health: HealthMonitor | None,
        redis_client: AsyncRedis | _Publisher | None = None,
        audit_session_factory: _AuditSessionFactory,
        workspace_cap: WorkspacePoolCap | None = None,
        llm_ready_guard: LlmReadinessGuard | None = None,
    ) -> None:
        self.registry = registry
        self.pool = pool
        self.health = health
        self.redis = redis_client if redis_client is not None else NullPublisher()
        self.audit_session_factory = audit_session_factory
        # Task 21：可选的、工作区级公平队列上限，叠在每服务商
        # 连接池之上。设置后，每次 invoke() 在触碰连接池前先
        # 预留一个工作区槽位。``None``（默认）保留既有测试
        # fixture 与 McpPool 内的旧软上限。
        self.workspace_cap = workspace_cap
        # 执行层安全门禁：接线后，除非工作区 LLM 已连接并通过
        # 校验，否则不派发任何工具调用。``None`` 为既有测试
        # fixture 保留旧行为；每一处生产接线（runner worker、
        # 本地 supervisor、API 生成器）都传
        # ``build_llm_ready_guard``。
        self.llm_ready_guard = llm_ready_guard

    async def invoke(
        self,
        *,
        explicit_provider: str | None,
        tool: str,
        arguments: dict[str, object],
        ctx: InvokeContext,
    ) -> McpToolResult:
        """端到端分发一次工具调用（路由 → 池 → 发布 → 审计）。

        成功时返回 :class:`McpToolResult`。在发布
        ``mcp.tool.end`` 事件并写入审计行之后，原样重抛
        :class:`McpToolTimeout` / :class:`McpToolFailed`，于是失败
        路径也具备可观测性与持久化。

        """
        if self.llm_ready_guard is not None:
            # 不变量「LLM 未校验 => MCP 不可用」：在路由、池、
            # 事件、审计之前就拒绝分发 —— 与下面的健康门禁
            # 遵循同一条「不派发」约定。
            await self.llm_ready_guard(ctx.workspace_id)

        provider = resolve_provider(
            self.registry,
            workspace_id=ctx.workspace_id,
            target_kind=ctx.target_kind,
            explicit=explicit_provider,
            overrides=ctx.routing_overrides,
        )
        if self.health is not None and not self.health.is_routable(provider.id):
            # 这一分支刻意不发布 / 不审计：服务商从未被真正
            # 分发到。调用方（runner）会把 McpToolFailed 翻译成
            # 步骤级故障，而该步骤行的变更监听器会自然
            # 补上审计。
            raise McpToolFailed(f"provider {provider.name} auto-disabled (DOWN past threshold)")

        arg_hash = hashlib.sha256(
            json.dumps(arguments, sort_keys=True, default=str).encode()
        ).hexdigest()
        await self._publish(ctx, "mcp.tool.start", {"provider": provider.name, "tool": tool})

        start = time.perf_counter()
        with tracer.start_as_current_span("mcp.invoke") as span:
            span.set_attribute("mcp.provider", provider.name)
            span.set_attribute("mcp.tool", tool)
            span.set_attribute("divine.workspace_id", ctx.workspace_id)
            span.set_attribute("divine.run_id", ctx.run_id or "")
            span.set_attribute("divine.step_id", ctx.step_id or "")

            try:
                # Task 21：工作区公平队列上限包住每服务商连接池。
                # ``workspace_cap`` 为 None 时落到旧代码路径，
                # 于是既有 fixture 照旧工作。
                async with (
                    self._workspace_slot(ctx.workspace_id),
                    self.pool.acquire(provider) as sess,
                ):
                    result = await sess.call_tool(
                        tool, arguments, timeout_seconds=provider.call_timeout_seconds
                    )
            except McpToolTimeout as exc:
                span.record_exception(exc)
                duration_ms = int((time.perf_counter() - start) * 1000)
                await self._finalize(
                    ctx, provider, tool, arg_hash, "timeout", duration_ms, str(exc)
                )
                raise
            except McpToolFailed as exc:
                span.record_exception(exc)
                duration_ms = int((time.perf_counter() - start) * 1000)
                await self._finalize(ctx, provider, tool, arg_hash, "failed", duration_ms, str(exc))
                raise

        await self._finalize(ctx, provider, tool, arg_hash, "ok", result.duration_ms, None)
        return result

    @contextlib.asynccontextmanager
    async def _workspace_slot(self, workspace_id: str) -> AsyncIterator[None]:
        """预留一个工作区槽位；未接上限时直接放过。

        把它拆出来，使 ``invoke()`` 热路径无论是否接上限
        都保持单个 ``async with``。

        """
        if self.workspace_cap is None:
            yield
            return
        async with self.workspace_cap.reserve(
            workspace_id,
            timeout=self.workspace_cap.queue_timeout_seconds,
        ):
            yield

    async def _publish(self, ctx: InvokeContext, event_name: str, data: dict[str, object]) -> None:
        """在 ``run:<run_id>`` 上发布一个事件（无 run 绑定时跳过）。

        事件载荷形状与 M1c WS 协议的其余部分一致：
        ``{"event": "<name>", "data": {"runId": ..., "stepId": ..., ...}}``。

        """
        if not ctx.run_id or self.redis is None:
            return
        payload: dict[str, object] = {
            "event": event_name,
            "data": {"runId": ctx.run_id, "stepId": ctx.step_id, **data},
        }
        with contextlib.suppress(Exception):
            await self.redis.publish(f"run:{ctx.run_id}", json.dumps(payload))

    async def _finalize(
        self,
        ctx: InvokeContext,
        provider: McpProviderConfig,
        tool: str,
        arg_hash: str,
        outcome: str,
        duration_ms: int,
        error: str | None,
    ) -> None:
        """发布 ``mcp.tool.end`` 并为一次调用追加审计行。"""
        await self._publish(
            ctx,
            "mcp.tool.end",
            {
                "provider": provider.name,
                "tool": tool,
                "outcome": outcome,
                "durationMs": duration_ms,
                "error": error,
            },
        )
        async with self.audit_session_factory() as session:
            await write_audit(
                session,
                workspace_id=ctx.workspace_id,
                user_id=ctx.actor_user_id,
                action="mcp.invoke",
                resource_type="mcp_provider",
                resource_id=provider.name,
                metadata={
                    "tool": tool,
                    "arg_hash": arg_hash,
                    "outcome": outcome,
                    "duration_ms": duration_ms,
                    "run_id": ctx.run_id,
                    "step_id": ctx.step_id,
                },
            )
            await session.commit()
