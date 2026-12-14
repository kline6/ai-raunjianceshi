""":class:`McpInvoker` 的工作区并发上限集成测试（M1c Task 21）。

``packages/mcp/tests/test_workspace_cap.py`` 里的纯 cap 单测只孤立地覆盖
队列语义。本模块验证的是**接线**：用 :class:`WorkspacePoolCap` 构造的
``McpInvoker`` 必须把 8 个并行 ``invoke()`` 调用经上限 4 串行化，
且永不越顶 —— 哪怕底层 provider 池本来乐意给更多。

我们塞进一个假 :class:`McpPool`，其 ``acquire`` 在进入时给峰值计数器
加一、退出时减一，于是断言落在池层**真实**的活跃会话数上
（也就是说，上限确实约束了实际工作，而不只是假设的槽位计数）。
该池的工具调用会在 ``asyncio.sleep`` 下短暂睡一下，
以此模拟一个非平凡步骤，足以让下面压测中的 8 次 invoke
之间产生重叠。
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from divine_mcp.invoker import InvokeContext, McpInvoker
from divine_mcp.models import McpProviderConfig, McpToolResult, McpTransport
from divine_mcp.registry import McpRegistry
from divine_mcp.workspace_cap import WorkspacePoolCap
from divine_shared.domain.enums import TargetKind

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.asyncio


# --- 桩件 ------------------------------------------------------------------


class _PeakTrackingPool:
    """记录活跃会话数的 :class:`McpPool` 替身。

    每次 ``acquire`` 在锁内给 ``live`` 加一，这样就能在重叠的
    协程之间抓到精确峰值。被产出的「session」是一个 MagicMock，
    其 ``call_tool`` 在短暂 sleep 后返回一个快速的
    :class:`McpToolResult` —— 足以让下面压测里的 8 次 invoke
    产生重叠。
    """

    def __init__(self) -> None:
        self.live = 0
        self.peak = 0
        self._lock = asyncio.Lock()

    @contextlib.asynccontextmanager
    async def acquire(self, _provider: McpProviderConfig) -> AsyncIterator[Any]:
        async with self._lock:
            self.live += 1
            if self.live > self.peak:
                self.peak = self.live

        async def _call_tool(
            tool: str,
            arguments: dict[str, object],
            *,
            timeout_seconds: float,
        ) -> McpToolResult:
            # 短暂 sleep，让协程真的在池内重叠
            await asyncio.sleep(0.02)
            return McpToolResult(ok=True, output={"tool": tool}, stdout="{}", duration_ms=20)

        sess = MagicMock()
        sess.call_tool = _call_tool
        try:
            yield sess
        finally:
            async with self._lock:
                self.live -= 1


class _RecordingRedis:
    async def publish(self, _channel: str, _payload: str) -> int:
        return 1


class _NullAuditSession:
    def add(self, _instance: object) -> None:
        return None

    async def commit(self) -> None:
        return None


class _NullAuditFactory:
    @contextlib.asynccontextmanager
    async def __call__(self) -> AsyncIterator[_NullAuditSession]:
        yield _NullAuditSession()


# --- 辅助函数 --------------------------------------------------------------


def _provider() -> McpProviderConfig:
    return McpProviderConfig(
        id="prov-fake",
        workspace_id="ws-cap",
        name="fake",
        kind="test",
        transport=McpTransport.STDIO,
        command=["/bin/true"],
    )


def _registry_with(provider: McpProviderConfig) -> McpRegistry:
    reg = McpRegistry()
    reg._by_workspace[provider.workspace_id] = {provider.name: provider}
    return reg


def _ctx(workspace_id: str, idx: int) -> InvokeContext:
    return InvokeContext(
        workspace_id=workspace_id,
        target_kind=TargetKind.CUSTOM,
        run_id=f"run-{idx}",
        step_id=f"step-{idx}",
        actor_user_id="u1",
    )


# --- 测试 ------------------------------------------------------------------


async def test_invoker_8_parallel_throttled_to_cap_4() -> None:
    """8 个并行 invoke() 协程、cap=4 → 池层峰值活跃数 ≤ 4。

    这是 MCP 单测里
    ``test_concurrent_8_throttled_to_max_4`` 的 runner 版孪生用例 ——
    上限是经 ``McpInvoker`` 接线的（不是孤立测试），而峰值在
    **池**边界上测量，从而证明上限确实串行化了真实工作，
    而不只是一个假设的计数器。
    """
    provider = _provider()
    registry = _registry_with(provider)
    pool = _PeakTrackingPool()
    cap = WorkspacePoolCap(max_per_workspace=4, queue_timeout_seconds=10.0)
    invoker = McpInvoker(
        registry=registry,
        pool=pool,  # type: ignore[arg-type]
        health=None,
        redis_client=_RecordingRedis(),  # type: ignore[arg-type]
        audit_session_factory=_NullAuditFactory(),
        workspace_cap=cap,
    )

    async def _one(i: int) -> McpToolResult:
        return await invoker.invoke(
            explicit_provider="fake",
            tool="t",
            arguments={"i": i},
            ctx=_ctx("ws-cap", i),
        )

    results = await asyncio.gather(*(_one(i) for i in range(8)))
    assert len(results) == 8
    assert all(r.ok for r in results)
    assert pool.peak <= 4, f"workspace cap not enforced — peak live was {pool.peak}"
    assert pool.peak >= 1
    # 计数器已排空。
    assert pool.live == 0
    assert cap.live("ws-cap") == 0


async def test_invoker_without_cap_runs_unthrottled() -> None:
    """没有 cap → invoker 跳过工作区串行化（遗留路径）。"""
    provider = _provider()
    registry = _registry_with(provider)
    pool = _PeakTrackingPool()
    invoker = McpInvoker(
        registry=registry,
        pool=pool,  # type: ignore[arg-type]
        health=None,
        redis_client=_RecordingRedis(),  # type: ignore[arg-type]
        audit_session_factory=_NullAuditFactory(),
        workspace_cap=None,
    )

    async def _one(i: int) -> McpToolResult:
        return await invoker.invoke(
            explicit_provider="fake",
            tool="t",
            arguments={"i": i},
            ctx=_ctx("ws-cap", i),
        )

    results = await asyncio.gather(*(_one(i) for i in range(8)))
    assert len(results) == 8
    # 没有 cap 时，峰值可能超过 4 —— 我们不猜具体数字，
    # 因为 asyncio 调度不确定性，但池子里至少要有一次
    # 接纳数超过 cap 值，才能证明另一个测试里确实是
    # 这个 cap 在做限流。
    assert pool.peak >= 5
