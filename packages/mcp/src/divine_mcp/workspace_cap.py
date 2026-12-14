"""工作区级公平队列会话上限（M1c Task 21）。

:mod:`divine_mcp.pool` 里的连接池已经通过在
``McpPool._workspace_live`` 上忙轮询，施加了一层软
工作区上限。该模型在小 N 稳态下够用，但在两种场景下会退化：

1. **跨服务商突发。** 当 8 个分属 8 个不同服务商的步骤同时触发时，
   每个服务商池只看到一次 acquire 就立即分发 ——
   工作区上限检查只在服务商池授予槽位*之后*才触发，
   于是在争用下存在竞态。
2. **背压公平性。** 在 50ms 循环上忙轮询不能保持 FIFO
   准入顺序；先醒来的协程先赢。在压力下这
   会产生饥饿模式：某些工作区的任务总是在排队，
   而另一些总能通过。

:class:`WorkspacePoolCap` 位于每服务商池*之上*。runner 用
``async with cap.reserve(workspace_id, timeout=...)`` 包住每次
``invoker.invoke``。在预留内部，invoker 可自由地从
:class:`McpPool` 取会话并调用工具；退出时预留递减并
通知 condition，好让下一个 FIFO 等待者醒来。

关键设计点：

* **Asyncio.Condition，等待期间显式释放锁。** Python 的
  ``Condition.wait()`` 会在整个等待期间释放其底层锁，
  并在返回前重新获取 —— 于是多个等待者可以经同一个
  condition 串行化而不发生活锁。
* **按工作区的计数映射**，以 ``workspace_id`` 为键。我们从不
  垃圾回收条目；字典占用受进程生命周期内*当前活跃*
  工作区数量限制（退出时计数降到
  零但键仍在，对每 worker 典型的 N≤1000 工作区
  来说没问题）。
* **带截止时间的等待。** 预留进入时取得一个单调
  截止时间。每次 ``wait()`` 调用都用 ``asyncio.wait_for`` 以
  剩余预算为界。超时时抛 :class:`McpPoolExhausted`，消息
  里点名工作区 + 上限，于是 runner 的步骤错误路径可以
  干净地呈现 ``reason=POOL_EXHAUSTED``。
* **释放时 notify_all。** 唤醒所有等待者，让每个都能重查
  计数；只有一个能成功自增（循环由 condition 保护），
  其余继续等待。这是正确的（不会丢失唤醒），且比更高效的
  ``notify(n)`` 记账更简单。

"""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from divine_mcp.errors import McpPoolExhausted

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class WorkspacePoolCap:
    """按工作区对并发 MCP 会话的公平队列上限。

    Args:
        max_per_workspace: 单个 ``workspace_id`` 允许持有的最大并发
            预留数。达到上限后预留经
            :class:`asyncio.Condition` 按 FIFO 排队。
        queue_timeout_seconds: 未显式传 ``timeout`` 的 :meth:`reserve`
            调用者的默认截止时间。对外暴露，使 invoker 能从 cap 上
            读到一份规范设置，而不是自己
            再存一份副本。

    """

    def __init__(
        self,
        *,
        max_per_workspace: int,
        queue_timeout_seconds: float = 30.0,
    ) -> None:
        if max_per_workspace < 1:
            msg = f"max_per_workspace must be >= 1, got {max_per_workspace}"
            raise ValueError(msg)
        self.max = max_per_workspace
        self.queue_timeout_seconds = queue_timeout_seconds
        self._counts: dict[str, int] = defaultdict(int)
        self._cond = asyncio.Condition()

    def live(self, workspace_id: str) -> int:
        """返回 ``workspace_id`` 当前的预留数（不加锁）。

        快照读取，供测试与可观测性使用 —— 调用方容忍略微
        陈旧的值，因为唯一消费者（压力测试里的峰值
        追踪）在读时包在 :meth:`reserve` 内，此时
        该计数已在整个上下文生命周期内被钉定。

        """
        return self._counts[workspace_id]

    @asynccontextmanager
    async def reserve(
        self,
        workspace_id: str,
        *,
        timeout: float | None = None,  # noqa: ASYNC109
    ) -> AsyncIterator[None]:
        """在上下文的整段生命周期内预留一个工作区槽位。

        协作式阻塞，直到该工作区的并发数低于
        :attr:`max`，或 ``timeout`` 预算耗尽。上下文退出时
        释放槽位并触发 ``notify_all``，即使被包裹的块
        抛出也不例外 —— 于是 :class:`McpToolFailed` / 取消
        都不会泄漏预留。

        Raises:
            McpPoolExhausted: 达到上限时 ``timeout`` 已耗尽。

        """
        budget = self.queue_timeout_seconds if timeout is None else timeout
        deadline = time.monotonic() + budget
        async with self._cond:
            while self._counts[workspace_id] >= self.max:
                wait_time = deadline - time.monotonic()
                if wait_time <= 0:
                    raise McpPoolExhausted(
                        f"workspace {workspace_id} session cap {self.max} reached"
                    )
                try:
                    await asyncio.wait_for(self._cond.wait(), timeout=wait_time)
                except TimeoutError as exc:
                    raise McpPoolExhausted(
                        f"workspace {workspace_id} queue timeout after {budget:.1f}s"
                    ) from exc
            self._counts[workspace_id] += 1
        try:
            yield
        finally:
            async with self._cond:
                self._counts[workspace_id] -= 1
                # 唤醒所有等待者 —— 上面的循环会重查计数，于是只有
                # 第一个 FIFO 准入者前进；其余重新等待。
                self._cond.notify_all()
