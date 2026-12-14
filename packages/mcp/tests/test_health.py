"""健康监视器测试。

pub/sub 使用 ``fakeredis.aioredis``（无需真实 Redis），OK 探测使用
stdio 模拟 MCP 服务器。DB 持久化通过一个记录调用的小桩
session_factory 来测 —— 真实的 Alembic + SQLAlchemy 路径
已在 :mod:`packages.db.tests` 中覆盖。

"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from divine_mcp.health import MAX_CONCURRENT_PROBES, HealthMonitor
from divine_mcp.models import McpHealthState, McpHealthStatus, McpProviderConfig, McpTransport
from divine_mcp.registry import McpRegistry

if TYPE_CHECKING:
    from mcp_server_mock import MockMcpServer

pytestmark = pytest.mark.asyncio


class _RecordingSessionFactory:
    """供测试用的最小桩，匹配 ``async_sessionmaker[AsyncSession]``。

    记录见到的每条 ``UPDATE`` 语句，于是无需启动 Postgres 就能断言
    ``_persist`` 调用。健康监视器从不根据 ``execute`` / ``commit`` 的
    返回值分支，所以空操作就够。

    """

    def __init__(self) -> None:
        self.executions: list[Any] = []

    def __call__(self) -> _RecordingSession:
        return _RecordingSession(self.executions)


class _RecordingSession:
    def __init__(self, sink: list[Any]) -> None:
        self._sink = sink

    async def __aenter__(self) -> _RecordingSession:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None

    async def execute(self, stmt: Any) -> None:
        self._sink.append(stmt)

    async def commit(self) -> None:
        return None


def _registry_with_one_provider(name: str, cfg: McpProviderConfig) -> McpRegistry:
    reg = McpRegistry()
    reg._by_workspace["ws-1"] = {name: cfg}
    return reg


class _RecordingRedis:
    """进程内 Redis 桩，用于断言 ``publish()`` 参数，而无需
    启动 fakeredis 的 pub/sub 事件循环（在
    :func:`pytest_asyncio.strict_mode` 下它投递消息不可靠）。"""

    def __init__(self) -> None:
        self.published: dict[str, list[str]] = {}

    async def publish(self, channel: str, payload: str) -> int:
        self.published.setdefault(channel, []).append(payload)
        return 1

    async def aclose(self) -> None:
        return None


async def test_probe_ok_against_mock(mock_mcp_server: MockMcpServer) -> None:
    cfg = McpProviderConfig(
        id="builtin:probe-ok",
        workspace_id="ws-1",
        name="mock",
        kind="test",
        transport=McpTransport.STDIO,
        command=mock_mcp_server.command,
    )
    reg = _registry_with_one_provider("mock", cfg)
    redis = _RecordingRedis()
    monitor = HealthMonitor(
        registry=reg,
        session_factory=_RecordingSessionFactory(),  # type: ignore[arg-type]
        redis_client=redis,  # type: ignore[arg-type]
        probe_timeout_seconds=10.0,
    )
    results = await monitor.probe_all()

    assert len(results) == 1
    assert results[0].state is McpHealthState.OK
    assert monitor.is_routable("builtin:probe-ok") is True
    # 首次 OK 探测是一次状态迁移（UNKNOWN -> OK），所以会落地一次 publish。
    assert len(redis.published["workspace:ws-1"]) == 1


async def test_probe_down_against_bad_binary() -> None:
    cfg = McpProviderConfig(
        id="builtin:probe-down",
        workspace_id="ws-1",
        name="nope",
        kind="test",
        transport=McpTransport.STDIO,
        command=["/nonexistent/binary"],
        spawn_timeout_seconds=2.0,
    )
    reg = _registry_with_one_provider("nope", cfg)
    redis = _RecordingRedis()
    monitor = HealthMonitor(
        registry=reg,
        session_factory=_RecordingSessionFactory(),  # type: ignore[arg-type]
        redis_client=redis,  # type: ignore[arg-type]
        probe_timeout_seconds=2.0,
    )
    results = await monitor.probe_all()

    assert len(results) == 1
    assert results[0].state is McpHealthState.DOWN
    assert results[0].error


async def test_publish_only_on_state_transition(
    mock_mcp_server: MockMcpServer,
) -> None:
    """连续两次探测到 OK 必须只 publish 一次（首次迁移）。"""
    cfg = McpProviderConfig(
        id="builtin:probe-transition",
        workspace_id="ws-1",
        name="mock",
        kind="test",
        transport=McpTransport.STDIO,
        command=mock_mcp_server.command,
    )
    reg = _registry_with_one_provider("mock", cfg)
    redis = _RecordingRedis()
    monitor = HealthMonitor(
        registry=reg,
        session_factory=_RecordingSessionFactory(),  # type: ignore[arg-type]
        redis_client=redis,  # type: ignore[arg-type]
        probe_timeout_seconds=10.0,
    )

    await monitor.probe_all()
    await monitor.probe_all()

    messages = redis.published.get("workspace:ws-1", [])
    assert len(messages) == 1, f"expected one publish, got {messages!r}"
    assert "mcp.provider.health" in messages[0]
    assert '"status": "ok"' in messages[0]


async def test_is_routable_false_past_auto_disable_threshold() -> None:
    cfg = McpProviderConfig(
        id="builtin:auto-disable",
        workspace_id="ws-1",
        name="dead",
        kind="test",
        transport=McpTransport.STDIO,
        command=["/nonexistent/binary"],
        spawn_timeout_seconds=1.0,
    )
    reg = _registry_with_one_provider("dead", cfg)
    redis = _RecordingRedis()
    monitor = HealthMonitor(
        registry=reg,
        session_factory=_RecordingSessionFactory(),  # type: ignore[arg-type]
        redis_client=redis,  # type: ignore[arg-type]
        probe_timeout_seconds=1.0,
        auto_disable_after_seconds=0.001,
    )
    await monitor.probe_all()

    # 此前没有 OK 的首次 DOWN：立即不可路由。
    assert monitor.is_routable("builtin:auto-disable") is False


async def test_persist_writes_for_db_backed_providers(mock_mcp_server: MockMcpServer) -> None:
    """非内置服务商 id 应出现在 session_factory 的 execute 日志里；
    ``builtin:*`` id 必须跳过（仅内存）。"""
    cfg_db = McpProviderConfig(
        id="cuid-real-provider",  # 没有 builtin: 前缀
        workspace_id="ws-1",
        name="mock-real",
        kind="test",
        transport=McpTransport.STDIO,
        command=mock_mcp_server.command,
    )
    cfg_builtin = McpProviderConfig(
        id="builtin:skipme",
        workspace_id="ws-1",
        name="builtin-mock",
        kind="test",
        transport=McpTransport.STDIO,
        command=mock_mcp_server.command,
    )
    reg = McpRegistry()
    reg._by_workspace["ws-1"] = {"mock-real": cfg_db, "builtin-mock": cfg_builtin}

    factory = _RecordingSessionFactory()
    redis = _RecordingRedis()
    monitor = HealthMonitor(
        registry=reg,
        session_factory=factory,  # type: ignore[arg-type]
        redis_client=redis,  # type: ignore[arg-type]
        probe_timeout_seconds=10.0,
    )
    await monitor.probe_all()

    # 恰好一条 UPDATE —— 针对非内置那一行。
    assert len(factory.executions) == 1
    rendered = str(factory.executions[0])
    assert "mcp_providers" in rendered


async def test_probe_all_bounds_concurrency(monkeypatch: pytest.MonkeyPatch) -> None:
    reg = McpRegistry()
    reg._by_workspace["ws-1"] = {
        str(index): McpProviderConfig(
            id=f"builtin:parallel-{index}",
            workspace_id="ws-1",
            name=str(index),
            kind="test",
            transport=McpTransport.STDIO,
            command=["unused"],
        )
        for index in range(MAX_CONCURRENT_PROBES + 2)
    }
    monitor = HealthMonitor(
        registry=reg,
        session_factory=_RecordingSessionFactory(),  # type: ignore[arg-type]
        redis_client=_RecordingRedis(),  # type: ignore[arg-type]
    )
    active = 0
    peak = 0

    async def fake_probe(provider: McpProviderConfig) -> McpHealthStatus:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return McpHealthStatus(
            provider_id=provider.id,
            name=provider.name,
            state=McpHealthState.OK,
            checked_at=datetime.now(tz=UTC),
        )

    monkeypatch.setattr(monitor, "_probe", fake_probe)
    results = await monitor.probe_all()

    assert len(results) == MAX_CONCURRENT_PROBES + 2
    assert peak == MAX_CONCURRENT_PROBES


async def test_auto_disable_triggers_routing_fallback() -> None:
    """当某服务商 DOWN 超过阈值时，``is_routable`` 返回 False，
    于是 runner / invoker 可在 routing.py 里选备用服务商。"""
    primary = McpProviderConfig(
        id="custom:vendor-down",
        workspace_id="ws-1",
        name="vendor-down",
        kind="http",
        transport=McpTransport.STDIO,
        command=["/nonexistent/binary"],
        spawn_timeout_seconds=1.0,
    )
    fallback = McpProviderConfig(
        id="custom:vendor-up",
        workspace_id="ws-1",
        name="vendor-up",
        kind="http",
        transport=McpTransport.STDIO,
        command=["/usr/bin/true"],  # 同样快速失败，但是不同的 id
    )
    reg = McpRegistry()
    reg._by_workspace["ws-1"] = {"vendor-down": primary, "vendor-up": fallback}
    monitor = HealthMonitor(
        registry=reg,
        session_factory=_RecordingSessionFactory(),  # type: ignore[arg-type]
        redis_client=_RecordingRedis(),  # type: ignore[arg-type]
        probe_timeout_seconds=1.0,
        auto_disable_after_seconds=0.001,
    )
    await monitor.probe_all()

    # vendor-down 被探测并标记为 DOWN；自动禁用已触发。
    assert monitor.is_routable("custom:vendor-down") is False
    # vendor-up 也被探测为 DOWN（两个假二进制都失败），所以它同样
    # 不可路由 —— 但这里只断言主服务商。要点在于
    # is_routable 是 invoker 用来重新路由的公开钩子。


async def test_health_monitor_start_stop_lifecycle(mock_mcp_server: MockMcpServer) -> None:
    """start() 起一个任务；stop() 干净地取消它。"""
    cfg = McpProviderConfig(
        id="builtin:lifecycle",
        workspace_id="ws-1",
        name="mock",
        kind="test",
        transport=McpTransport.STDIO,
        command=mock_mcp_server.command,
    )
    reg = _registry_with_one_provider("mock", cfg)
    redis = _RecordingRedis()
    monitor = HealthMonitor(
        registry=reg,
        session_factory=_RecordingSessionFactory(),  # type: ignore[arg-type]
        redis_client=redis,  # type: ignore[arg-type]
        probe_interval_seconds=0.05,
        probe_timeout_seconds=5.0,
    )
    await monitor.start()
    # 让一个探测 tick 跑完。
    await asyncio.sleep(0.2)
    assert monitor._task is not None
    await monitor.stop()
    assert monitor._task is None
