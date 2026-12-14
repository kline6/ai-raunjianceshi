"""后台 MCP 健康监视器。

单个 ``asyncio.Task`` 每 ``PROBE_INTERVAL_SECONDS`` 跳一次，对跨所有
工作区注册的每个服务商打开全新会话并跑一次 ``list_tools()`` 冒烟。
结果只有三种：

* ``OK`` —— 工具返回至少一个条目。
* ``DEGRADED`` —— 握手成功，但 ``tools/list`` 返回空列表。
* ``DOWN`` —— 任何环节抛出（握手失败、传输断开等）。

监视器把 ``health_status`` + ``last_health_at`` 持久化到
``mcp_providers`` 行（仅对非内置服务商 —— 内置规格存活于
进程内存，从不持久化）。在每次*状态跃迁*时（而不是每次探测），
它在工作区的 Redis 频道 ``workspace:<id>`` 上发布
``mcp.provider.health``，于是 M1c 的 WS 网关能扇出到实时 UI。

路由自动禁用：一旦某服务商 DOWN 超过
:data:`AUTO_DISABLE_AFTER_SECONDS`（5 分钟），:meth:`is_routable`
返回 ``False``，于是 runner / invoker 可以落到别的服务商，
而不是重试一个已知死掉的。``OK`` 会重置计时器。

"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import case, update

from divine_mcp.client import open_session
from divine_mcp.models import McpHealthState, McpHealthStatus

if TYPE_CHECKING:
    from redis.asyncio import Redis as AsyncRedis
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from divine_mcp.models import McpProviderConfig
    from divine_mcp.registry import McpRegistry

log = structlog.get_logger(__name__)

PROBE_INTERVAL_SECONDS = 60
PROBE_TIMEOUT_SECONDS = 5.0
AUTO_DISABLE_AFTER_SECONDS = 300
MAX_CONCURRENT_PROBES = 10


class HealthMonitor:
    """异步后台探测 + 数据库更新 + Redis 发布。"""

    def __init__(
        self,
        *,
        registry: McpRegistry,
        session_factory: async_sessionmaker[AsyncSession],
        redis_client: AsyncRedis,
        probe_interval_seconds: float = PROBE_INTERVAL_SECONDS,
        probe_timeout_seconds: float = PROBE_TIMEOUT_SECONDS,
        auto_disable_after_seconds: float = AUTO_DISABLE_AFTER_SECONDS,
    ) -> None:
        self.registry = registry
        self.session_factory = session_factory
        self.redis = redis_client
        self.probe_interval_seconds = probe_interval_seconds
        self.probe_timeout_seconds = probe_timeout_seconds
        self.auto_disable_after_seconds = auto_disable_after_seconds
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._last_ok_monotonic: dict[str, float] = {}
        self._last_state: dict[str, McpHealthState] = {}

    # -- 生命周期 ---------------------------------------------------------

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run_cycle(), name="mcp-health-monitor")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            with contextlib.suppress(Exception):
                await self._task
            self._task = None

    async def _run_cycle(self) -> None:
        await self._probe_cycle()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stop.wait(), timeout=self.probe_interval_seconds)
        if not self._stop.is_set():
            self._task = asyncio.create_task(self._run_cycle(), name="mcp-health-monitor")

    async def _probe_cycle(self) -> None:
        try:
            await self.probe_all()
        except Exception:  # pragma: no cover — logged, never raised
            log.exception("mcp.health.loop_error")

    # -- 公开 API --------------------------------------------------------

    async def probe_all(self) -> list[McpHealthStatus]:
        """对每个已注册服务商探测一次。返回得到的状态。"""
        semaphore = asyncio.Semaphore(MAX_CONCURRENT_PROBES)

        async def probe_one(provider: McpProviderConfig) -> McpHealthStatus:
            async with semaphore:
                return await self._probe(provider)

        providers = [
            (workspace_id, provider)
            for workspace_id in self.registry.workspace_ids
            for provider in self.registry.list_for_workspace(workspace_id)
        ]
        statuses = list(
            await asyncio.gather(*(probe_one(provider) for _workspace_id, provider in providers))
        )
        await self._persist_many(
            [
                (provider, status)
                for (_workspace_id, provider), status in zip(providers, statuses, strict=True)
            ]
        )
        for (workspace_id, provider), status in zip(providers, statuses, strict=True):
            await self._maybe_publish(workspace_id, provider, status)
        return statuses

    def is_routable(self, provider_id: str) -> bool:
        """服务商 DOWN 超过自动禁用阈值后返回 False。

        ``UNKNOWN``（从未探测过）与 ``OK`` / ``DEGRADED`` 都可路由。``DOWN``
        在最后一次 OK 之后的 :data:`auto_disable_after_seconds` 内仍可路由
        （若从未 OK 过，则从第一次 DOWN 起算）—— 这把一次抖动探测的
        恢复机会留给 runner，之后才把该服务商标为
        不可路由。

        """
        state = self._last_state.get(provider_id, McpHealthState.UNKNOWN)
        if state != McpHealthState.DOWN:
            return True
        last_ok = self._last_ok_monotonic.get(provider_id)
        if last_ok is None:
            return False
        return (time.monotonic() - last_ok) <= self.auto_disable_after_seconds

    # -- 探测 -------------------------------------------------------------

    async def _probe(self, provider: McpProviderConfig) -> McpHealthStatus:
        start = time.perf_counter()
        try:
            sess = await asyncio.wait_for(
                open_session(provider), timeout=self.probe_timeout_seconds
            )
        except Exception as exc:
            return McpHealthStatus(
                provider_id=provider.id,
                name=provider.name,
                state=McpHealthState.DOWN,
                latency_ms=int((time.perf_counter() - start) * 1000),
                error=str(exc),
                checked_at=datetime.now(tz=UTC),
            )

        try:
            tools = await asyncio.wait_for(sess.list_tools(), timeout=self.probe_timeout_seconds)
            latency_ms = int((time.perf_counter() - start) * 1000)
            state = McpHealthState.OK if tools else McpHealthState.DEGRADED
            return McpHealthStatus(
                provider_id=provider.id,
                name=provider.name,
                state=state,
                latency_ms=latency_ms,
                checked_at=datetime.now(tz=UTC),
            )
        except Exception as exc:
            return McpHealthStatus(
                provider_id=provider.id,
                name=provider.name,
                state=McpHealthState.DOWN,
                latency_ms=int((time.perf_counter() - start) * 1000),
                error=str(exc),
                checked_at=datetime.now(tz=UTC),
            )
        finally:
            with contextlib.suppress(Exception):
                await sess.cleanup()

    # -- 持久化 + pubsub ---------------------------------------------

    async def _persist_many(self, results: list[tuple[McpProviderConfig, McpHealthStatus]]) -> None:
        persisted = [item for item in results if not item[0].id.startswith("builtin:")]
        if not persisted:
            return
        from divine_db.models.mcp_provider import McpProvider  # 延迟导入

        states = {provider.id: status.state.value for provider, status in persisted}
        checked_at = {provider.id: status.checked_at for provider, status in persisted}
        stmt = (
            update(McpProvider)
            .where(McpProvider.id.in_(states))
            .values(
                health_status=case(states, value=McpProvider.id),
                last_health_at=case(checked_at, value=McpProvider.id),
            )
        )
        async with self.session_factory() as session:
            await session.execute(stmt)
            await session.commit()

    async def _maybe_publish(
        self,
        workspace_id: str,
        provider: McpProviderConfig,
        status: McpHealthStatus,
    ) -> None:
        prev = self._last_state.get(provider.id)
        if status.state == McpHealthState.OK:
            self._last_ok_monotonic[provider.id] = time.monotonic()
        if prev == status.state:
            return
        self._last_state[provider.id] = status.state
        payload = {
            "event": "mcp.provider.health",
            "data": {
                "providerId": provider.id,
                "name": provider.name,
                "status": status.state.value,
                "latencyMs": status.latency_ms,
                "error": status.error,
            },
        }
        await self.redis.publish(f"workspace:{workspace_id}", json.dumps(payload))
