"""针对 stdio 模拟 MCP 服务器的连接池测试。"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from divine_mcp.errors import McpPoolExhausted, McpToolFailed
from divine_mcp.models import McpProviderConfig, McpTransport
from divine_mcp.pool import McpPool

if TYPE_CHECKING:
    from mcp_server_mock import MockMcpServer

pytestmark = pytest.mark.asyncio


def _cfg(command: list[str], **overrides: Any) -> McpProviderConfig:
    return McpProviderConfig(
        id="prov-stdio-mock",
        workspace_id="ws",
        name="mock",
        kind="test",
        transport=McpTransport.STDIO,
        command=command,
        **overrides,
    )


async def test_pool_reuses_idle_session(mock_mcp_server: MockMcpServer) -> None:
    pool = McpPool()
    try:
        cfg = _cfg(mock_mcp_server.command, max_sessions=1)
        async with pool.acquire(cfg) as s1:
            await s1.call_tool("echo", {"i": 1}, timeout_seconds=10.0)
            invocations_first = s1.invocations
        async with pool.acquire(cfg) as s2:
            # 复用 —— 调用计数会粘在会话对象上。
            assert s2.invocations == invocations_first
    finally:
        await pool.shutdown()


async def test_pool_caps_at_max_sessions(mock_mcp_server: MockMcpServer) -> None:
    pool = McpPool(queue_timeout_seconds=0.3)
    cfg = _cfg(mock_mcp_server.command, max_sessions=2)
    try:
        async with pool.acquire(cfg), pool.acquire(cfg):
            with pytest.raises(McpPoolExhausted):
                async with pool.acquire(cfg):
                    pass
    finally:
        await pool.shutdown()


async def test_pool_evicts_on_idle_ttl(mock_mcp_server: MockMcpServer) -> None:
    pool = McpPool()
    cfg = _cfg(mock_mcp_server.command, max_sessions=1, idle_ttl_seconds=0)
    try:
        async with pool.acquire(cfg) as s1:
            await s1.call_tool("echo", {}, timeout_seconds=10.0)
            invocations_first = s1.invocations
        # idle_ttl_seconds=0 意味着归还时立即回收
        # —— 下一次 acquire 必须拉起一个新会话。
        async with pool.acquire(cfg) as s2:
            assert s2.invocations == 0
            assert s2 is not s1
            # 计数已重置，证明不是同一个对象。
            assert invocations_first >= 1
    finally:
        await pool.shutdown()


async def test_pool_recycles_session_on_exception(mock_mcp_server: MockMcpServer) -> None:
    pool = McpPool()
    cfg = _cfg(mock_mcp_server.command, max_sessions=1)
    try:
        with pytest.raises(RuntimeError):
            async with pool.acquire(cfg):
                raise RuntimeError("boom")
        # 会话已被销毁 —— 下一次 acquire 拉起新的。
        async with pool.acquire(cfg) as s2:
            assert s2.invocations == 0
    finally:
        await pool.shutdown()


async def test_pool_preserves_session_on_mcp_tool_failed(mock_mcp_server: MockMcpServer) -> None:
    pool = McpPool()
    cfg = _cfg(mock_mcp_server.command, max_sessions=1)
    try:
        with pytest.raises(McpToolFailed):
            async with pool.acquire(cfg) as s1:
                await s1.call_tool("echo", {"i": 1}, timeout_seconds=10.0)
                invocations_first = s1.invocations
                raise McpToolFailed("element not found")
        # 会话未被销毁 —— 下一次 acquire 复用同一个会话。
        async with pool.acquire(cfg) as s2:
            assert s2.invocations == invocations_first
    finally:
        await pool.shutdown()


async def test_pool_workspace_cap(mock_mcp_server: MockMcpServer) -> None:
    pool = McpPool(queue_timeout_seconds=0.3, workspace_cap=1)
    try:
        cfg_a = _cfg(mock_mcp_server.command, max_sessions=2)
        # 同一工作区里的第二个服务商也应受工作区级上限约束，
        # 即使每个服务商单独来看都还能
        # 容纳更多会话。
        cfg_b = McpProviderConfig(
            id="prov-stdio-mock-2",
            workspace_id="ws",
            name="mock-2",
            kind="test",
            transport=McpTransport.STDIO,
            command=mock_mcp_server.command,
            max_sessions=2,
        )
        async with pool.acquire(cfg_a):
            with pytest.raises(McpPoolExhausted):
                async with pool.acquire(cfg_b):
                    pass
    finally:
        await pool.shutdown()


async def test_pool_concurrent_acquires_serialise(mock_mcp_server: MockMcpServer) -> None:
    """在 max=1 的池上，两个并发 acquire 经 condition 串行化。"""
    pool = McpPool(queue_timeout_seconds=5.0)
    cfg = _cfg(mock_mcp_server.command, max_sessions=1)
    order: list[str] = []

    async def worker(label: str, delay: float) -> None:
        async with pool.acquire(cfg) as sess:
            order.append(f"enter:{label}")
            await sess.call_tool("echo", {"l": label}, timeout_seconds=10.0)
            await asyncio.sleep(delay)
            order.append(f"exit:{label}")

    try:
        await asyncio.gather(worker("a", 0.05), worker("b", 0.0))
    finally:
        await pool.shutdown()

    # 两个 worker 必须按串行顺序进出 —— 不重叠。
    assert order[0].startswith("enter:")
    assert order[1].startswith("exit:") and order[1].split(":")[1] == order[0].split(":")[1]
    assert order[2].startswith("enter:")
    assert order[3].startswith("exit:") and order[3].split(":")[1] == order[2].split(":")[1]


async def test_workspace_cap_reuses_own_idle_session() -> None:
    """工作区满额时可以复用空闲会话但不能再新开一个。"""
    from divine_mcp.providers.builtin_specs import BUILTIN_SPECS

    provider = next(cfg for cfg in BUILTIN_SPECS if cfg.name == "api-http-mcp")
    pool = McpPool(queue_timeout_seconds=0.1, workspace_cap=1)
    try:
        async with pool.acquire(provider) as first:
            with pytest.raises(McpPoolExhausted):
                async with pool.acquire(provider):
                    pass
        async with pool.acquire(provider) as second:
            assert second is first
    finally:
        await pool.shutdown()
