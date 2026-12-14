"""每服务商连接池，带 LRU + TTL + 最大会话上限。

每个 :class:`McpProviderConfig.id` 拥有自己的 :class:`_ProviderPool` 实例，
放在顶层 :class:`McpPool` 里。连接池在首次 acquire 时惰性创建，
受单个注册表级 ``_lock`` 保护（于是同一服务商 id 上的两个并发
acquire 共享一个池，而不是竞态）。

每个池的并发模型：
* 一个空闲会话 ``deque``（新的在右，旧的在左）。
* ``live`` 统计已启动但未清理的会话。
* 单个 ``asyncio.Condition`` 仲裁一切：会话归位或槽位释放时唤醒
  等待者。
* Acquire 路径：
    1. 弹出最新的空闲会话；若其空闲 TTL 已过则丢弃。
    2. 若未达 ``max_sessions``，预留一个槽位（``live += 1``）并启动。
    3. 否则按剩余排队预算在 condition 上等待；预算耗尽则抛
       :class:`McpPoolExhausted`。
* 启动发生在 condition 锁*之外*，避免 ``open_session`` 做 IO 时阻塞
  整个池；失败会释放已预留的槽位。

工作区上限（``DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE``，默认 16）是
惰性执行的：``McpPool`` 跟踪它拥有的所有服务商在某工作区的总
``live`` 计数。仅新建会话时检查上限。本池已有的空闲会话可复用至 TTL 到期。

"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import os
import time
from typing import TYPE_CHECKING

import structlog

from divine_mcp.client import McpSession, open_session
from divine_mcp.errors import McpPoolExhausted, McpToolFailed

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from divine_mcp.models import McpProviderConfig

log = structlog.get_logger(__name__)

_DEFAULT_WORKSPACE_CAP_ENV = "DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE"
_DEFAULT_WORKSPACE_CAP = 16


def _resolve_workspace_cap() -> int:
    raw = os.environ.get(_DEFAULT_WORKSPACE_CAP_ENV)
    if not raw:
        return _DEFAULT_WORKSPACE_CAP
    try:
        value = int(raw)
    except ValueError:
        log.warning("mcp.pool.invalid_workspace_cap", value=raw)
        return _DEFAULT_WORKSPACE_CAP
    return max(1, value)


class _ProviderPool:
    """单个服务商的会话池。由 :class:`McpPool` 拥有。"""

    def __init__(self, provider: McpProviderConfig) -> None:
        self.provider = provider
        self.idle: collections.deque[McpSession] = collections.deque()
        self.live = 0
        self.cond = asyncio.Condition()

    async def acquire(
        self, *, queue_timeout: float, workspace_live: Callable[[str], int], workspace_cap: int
    ) -> McpSession:
        """弹出一个空闲会话或启动新会话，遵守 ``max_sessions``。

        有空闲会话时立即返回，否则以 ``queue_timeout`` 秒为预算在
        condition 上等待。预算耗尽时抛
        :class:`McpPoolExhausted`。

        """
        deadline = time.monotonic() + queue_timeout
        async with self.cond:
            while True:
                # 先排空过期的空闲会话。
                while self.idle:
                    sess = self.idle.pop()
                    if time.monotonic() - sess.last_used_at >= self.provider.idle_ttl_seconds:
                        await sess.cleanup()
                        self.live -= 1
                        self.cond.notify()
                        continue
                    return sess
                # live 包含空闲会话。只有预留新槽位才需要检查工作区上限。
                workspace_full = workspace_live(self.provider.workspace_id) >= workspace_cap
                if not workspace_full and self.live < self.provider.max_sessions:
                    self.live += 1
                    break
                wait_time = deadline - time.monotonic()
                if wait_time <= 0:
                    if workspace_full:
                        raise McpPoolExhausted(
                            f"workspace cap reached ({workspace_cap}) for {self.provider.workspace_id}"
                        )
                    raise McpPoolExhausted(f"pool exhausted for {self.provider.name}")
                # 其他服务商归还会话不会通知本池。沿用 50ms 周期复查共享上限。
                if workspace_full:
                    wait_time = min(wait_time, 0.05)
                try:
                    await asyncio.wait_for(self.cond.wait(), timeout=wait_time)
                except TimeoutError:
                    continue

        # 在锁外启动，于是慢速 open 不会阻塞整个池。
        try:
            sess = await open_session(self.provider)
        except BaseException:
            async with self.cond:
                self.live -= 1
                self.cond.notify_all()
            raise
        return sess

    async def release(self, sess: McpSession, *, recycle: bool = False) -> None:
        """把会话归还到空闲 deque；``recycle`` 置位时销毁它。

        调用方的工具调用抛出时 ``recycle`` 应为 ``True`` ——
        底层传输可能处于未知状态的会话不能复用。

        """
        async with self.cond:
            cap_value = self.provider.config_json.get("max_requests_per_session", 1000)
            try:
                max_invocations = int(cap_value)
            except (TypeError, ValueError):
                max_invocations = 1000
            destroy = (
                recycle
                or self.provider.idle_ttl_seconds <= 0
                or sess.invocations >= max_invocations
            )
            if destroy:
                self.live -= 1
            else:
                sess.last_used_at = time.monotonic()
                self.idle.append(sess)
            self.cond.notify()
        # 在锁外清理 —— 拆除会话可能要花时间。
        if destroy:
            with contextlib.suppress(Exception):
                await sess.cleanup()

    async def shutdown(self) -> None:
        async with self.cond:
            sessions = list(self.idle)
            self.idle.clear()
            self.live -= len(sessions)
            self.cond.notify_all()
        for sess in sessions:
            with contextlib.suppress(Exception):
                await sess.cleanup()


class McpPool:
    """顶层池注册表 —— 每个服务商 id 一个 :class:`_ProviderPool`。"""

    def __init__(
        self,
        *,
        queue_timeout_seconds: float = 30.0,
        workspace_cap: int | None = None,
    ) -> None:
        self._pools: dict[str, _ProviderPool] = {}
        self._lock = asyncio.Lock()
        self.queue_timeout_seconds = queue_timeout_seconds
        self._workspace_cap = workspace_cap or _resolve_workspace_cap()

    async def _get_pool(self, provider: McpProviderConfig) -> _ProviderPool:
        async with self._lock:
            pool = self._pools.get(provider.id)
            if pool is None:
                pool = _ProviderPool(provider)
                self._pools[provider.id] = pool
            return pool

    def _workspace_live(self, workspace_id: str) -> int:
        return sum(
            pool.live for pool in self._pools.values() if pool.provider.workspace_id == workspace_id
        )

    @contextlib.asynccontextmanager
    async def acquire(self, provider: McpProviderConfig) -> AsyncIterator[McpSession]:
        """在 ``async with`` 块期间租用一个会话。

        Raises:
            McpPoolExhausted: 服务商自己的池已满，*或* 工作区上限
                被占满且直到队列超时仍未释放。

        """
        pool = await self._get_pool(provider)
        sess = await pool.acquire(
            queue_timeout=self.queue_timeout_seconds,
            workspace_live=self._workspace_live,
            workspace_cap=self._workspace_cap,
        )
        recycle = False
        try:
            yield sess
        except McpToolFailed:
            # 应用层工具失败（如元素缺失、断言不匹配）不会破坏传输或
            # 浏览器状态。保留该会话，好让失败后的截图与录屏记录下
            # 真实的失败现场。
            raise
        except Exception:
            recycle = True
            raise
        finally:
            await pool.release(sess, recycle=recycle)

    async def recycle_provider(self, provider_id: str) -> None:
        """关闭并移除某个服务商 id 的所有活跃 / 空闲会话。"""
        async with self._lock:
            pool = self._pools.pop(provider_id, None)
        if pool is not None:
            await pool.shutdown()

    async def shutdown(self) -> None:
        async with self._lock:
            pools = list(self._pools.values())
            self._pools.clear()
        for pool in pools:
            await pool.shutdown()
