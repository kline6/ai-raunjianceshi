"""WorkspacePoolCap 公平队列压力测试（M1c Task 21）。

隔离地驱动 :class:`WorkspacePoolCap` —— 无 MCP 会话、无池 —— 于是
我们能在不与 stdio 模拟耦合的情况下断言*队列*语义。四个
测试覆盖契约：

* :func:`test_reserve_decrements_on_exit` —— 计数回到基线。
* :func:`test_blocks_when_at_cap_releases_on_completion` —— 持有者退出
  的瞬间等待者就醒来。
* :func:`test_raises_pool_exhausted_on_timeout` —— 截止时间路径抛
  :class:`McpPoolExhausted`（于是 runner 翻译成 ``POOL_EXHAUSTED``）。
* :func:`test_concurrent_8_throttled_to_max_4` —— 8 个协程猛打上限 4
  的 cap；测试通过上下文内原子计数器跟踪 ``live`` 峰值，并
  断言该工作区从未超过上限。这就是整个 Task 21
  设计所服务的头条不变量。

"""

from __future__ import annotations

import asyncio

import pytest
from divine_mcp.errors import McpPoolExhausted
from divine_mcp.workspace_cap import WorkspacePoolCap

pytestmark = pytest.mark.asyncio


async def test_reserve_decrements_on_exit() -> None:
    """一次预留周期结束后工作区计数归零。"""
    cap = WorkspacePoolCap(max_per_workspace=2)
    assert cap.live("ws-a") == 0
    async with cap.reserve("ws-a", timeout=1.0):
        assert cap.live("ws-a") == 1
    assert cap.live("ws-a") == 0


async def test_reserve_decrements_on_exception() -> None:
    """即使被包裹的块抛出，槽位也会释放。"""
    cap = WorkspacePoolCap(max_per_workspace=1)
    with pytest.raises(RuntimeError, match="boom"):
        async with cap.reserve("ws-a", timeout=1.0):
            assert cap.live("ws-a") == 1
            raise RuntimeError("boom")
    assert cap.live("ws-a") == 0


async def test_blocks_when_at_cap_releases_on_completion() -> None:
    """第一个持有者退出的瞬间，第二个等待者就解除阻塞。"""
    cap = WorkspacePoolCap(max_per_workspace=1)
    holder_entered = asyncio.Event()
    waiter_entered = asyncio.Event()
    release_holder = asyncio.Event()

    async def _holder() -> None:
        async with cap.reserve("ws-a", timeout=5.0):
            holder_entered.set()
            await release_holder.wait()

    async def _waiter() -> None:
        async with cap.reserve("ws-a", timeout=5.0):
            waiter_entered.set()

    holder_task = asyncio.create_task(_holder())
    await holder_entered.wait()
    waiter_task = asyncio.create_task(_waiter())
    # 给等待者一次真正尝试进入的机会；断言持有者占用期间
    # 它仍被阻塞。
    await asyncio.sleep(0.05)
    assert not waiter_entered.is_set()
    assert cap.live("ws-a") == 1

    release_holder.set()
    await asyncio.wait_for(waiter_task, timeout=1.0)
    assert waiter_entered.is_set()
    await holder_task
    assert cap.live("ws-a") == 0


async def test_raises_pool_exhausted_on_timeout() -> None:
    """超出预算的等待者抛 McpPoolExhausted。"""
    cap = WorkspacePoolCap(max_per_workspace=1)
    holder_entered = asyncio.Event()
    release_holder = asyncio.Event()

    async def _holder() -> None:
        async with cap.reserve("ws-a", timeout=5.0):
            holder_entered.set()
            await release_holder.wait()

    holder_task = asyncio.create_task(_holder())
    await holder_entered.wait()

    try:
        with pytest.raises(McpPoolExhausted) as exc_info:
            async with cap.reserve("ws-a", timeout=0.05):
                pytest.fail("waiter must not enter — cap was full")
        assert "ws-a" in str(exc_info.value)
        assert exc_info.value.code == "MCP_POOL_EXHAUSTED"
    finally:
        release_holder.set()
        await holder_task


async def test_other_workspace_unaffected_by_full_cap() -> None:
    """ws-a 的上限占满不得阻塞 ws-b 的预留（cap 是按工作区的）。"""
    cap = WorkspacePoolCap(max_per_workspace=1)
    held = asyncio.Event()
    release = asyncio.Event()

    async def _hold_a() -> None:
        async with cap.reserve("ws-a", timeout=5.0):
            held.set()
            await release.wait()

    holder = asyncio.create_task(_hold_a())
    await held.wait()

    # ws-a 处于上限时，ws-b 的预留立即完成。
    async with cap.reserve("ws-b", timeout=0.1):
        assert cap.live("ws-b") == 1
        assert cap.live("ws-a") == 1
    assert cap.live("ws-b") == 0

    release.set()
    await holder


async def test_concurrent_8_throttled_to_max_4() -> None:
    """头条压力测试：8 个并行预留，cap=4 → 峰值 live ≤ 4。

    每个协程在 cap 上下文*内部*递增峰值追踪器（于是
    计数器只反映真正被准入的协程），并
    sleep 一小会儿以最大化重叠。cap 的正确性
    由峰值来断言：任何时刻若内部协程数 >4，则该 cap
    已被破坏。

    """
    cap = WorkspacePoolCap(max_per_workspace=4)
    live = 0
    peak = 0
    lock = asyncio.Lock()
    admitted = 0

    async def _worker(i: int) -> int:
        nonlocal live, peak, admitted
        async with cap.reserve("ws-a", timeout=5.0):
            async with lock:
                live += 1
                admitted += 1
                if live > peak:
                    peak = live
            # 错开启动，让多个协程在 cap 内部重叠。
            await asyncio.sleep(0.02)
            async with lock:
                live -= 1
        return i

    results = await asyncio.gather(*(_worker(i) for i in range(8)))
    assert sorted(results) == list(range(8))
    assert admitted == 8
    assert peak <= 4, f"workspace cap broken — peak live count was {peak}"
    assert peak >= 1
    assert cap.live("ws-a") == 0


async def test_invalid_max_per_workspace_raises() -> None:
    """护栏：零 / 负的 cap 是程序员 bug —— 要大声失败。"""
    with pytest.raises(ValueError, match="max_per_workspace"):
        WorkspacePoolCap(max_per_workspace=0)
