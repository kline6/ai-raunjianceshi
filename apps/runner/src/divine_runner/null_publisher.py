"""本地模式下的空操作 pub/sub —— 在没有 Redis broker 的情况下满足
:func:`divine_runner.jobs.run_test_case.run_test_case` 与
:class:`divine_mcp...McpInvoker` 所消费的 ``publish``/``incr`` 协议。

实时日志分发被丢弃（本地看板从数据库读最终状态，
而不是走实时通道）。计数器保留在进程内，以便与
回读它们的调用方保持一致。
"""

from __future__ import annotations

from divine_mcp.invoker import NullPublisher

__all__ = ["NullPublisher"]
