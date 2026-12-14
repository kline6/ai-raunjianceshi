"""McpInvoker 测试 —— 池 + 路由 + 审计 + Redis 事件端到端。

这些测试对着 stdio 模拟 MCP 服务器驱动 invoker。Redis pub/sub
由进程内记录桩捕获（与 :mod:`packages.mcp.tests.test_health` 同一
套路），于是我们能断言精确的事件载荷序列，而不必付出
fakeredis pub/sub 事件循环的代价。

审计由一个记录每次 ``add()`` 的小桩会话捕获 ——
``AuditLog`` 行累积在测试可检查的列表里。真实的
SQLAlchemy + Postgres 路径在 :mod:`packages.db.tests.test_audit` 中演练。

两个失败路径测试分别演练 :class:`McpToolTimeout`（用 0.05s 的
``call_timeout_seconds`` 打模拟服务的 ``echo``，并用 sleep 参数
把它拖慢）与 :class:`McpToolFailed`（经模拟服务的 ``boom`` 工具）。

"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import pytest
from divine_mcp.errors import McpToolFailed, McpToolTimeout
from divine_mcp.invoker import InvokeContext, McpInvoker
from divine_mcp.models import McpProviderConfig, McpTransport
from divine_mcp.pool import McpPool
from divine_mcp.registry import McpRegistry
from divine_shared.domain.enums import TargetKind

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from mcp_server_mock import MockMcpServer

pytestmark = pytest.mark.asyncio


# --- 测试替身 -------------------------------------------------------------


class _RecordingRedis:
    """进程内 Redis 桩，匹配 ``publish`` 方法形状。

    与 :mod:`test_health` 同一套路 —— 绕开 fakeredis pub/sub 在
    :data:`asyncio_mode = "strict"` 下的时序怪癖。

    """

    def __init__(self) -> None:
        self.published: dict[str, list[str]] = {}

    async def publish(self, channel: str, payload: str) -> int:
        self.published.setdefault(channel, []).append(payload)
        return 1

    async def aclose(self) -> None:
        return None


class _RecordingAuditSession:
    """捕获经 :func:`write_audit` 写入的每条 ``AuditLog`` 行。"""

    def __init__(self, sink: list[Any]) -> None:
        self._sink = sink

    def add(self, instance: object) -> None:
        self._sink.append(instance)

    async def commit(self) -> None:
        return None


class _RecordingAuditFactory:
    """``async_sessionmaker`` 形状的工厂，产出记录型会话。"""

    def __init__(self) -> None:
        self.rows: list[Any] = []

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[_RecordingAuditSession]:
        yield _RecordingAuditSession(self.rows)


# --- 构建器 ---------------------------------------------------------------


def _registry_with(name: str, cfg: McpProviderConfig) -> McpRegistry:
    reg = McpRegistry()
    reg._by_workspace["ws"] = {name: cfg}
    return reg


def _mock_cfg(command: list[str], **overrides: Any) -> McpProviderConfig:
    return McpProviderConfig(
        id="builtin:mock",
        workspace_id="ws",
        name="mock",
        kind="test",
        transport=McpTransport.STDIO,
        command=command,
        **overrides,
    )


# AuditLog.user_id 是 UUID(as_uuid=True)：只有 UUID 形状的主体能持久化
# （coerce_user_id 会把符号 id 降为 None），所以 fixture 里的主体用 UUID。
_ACTOR_ID = uuid.UUID("00000000-0000-0000-0000-0000000000a1")


def _ctx(*, run_id: str | None = "r1", step_id: str | None = "s1") -> InvokeContext:
    return InvokeContext(
        workspace_id="ws",
        target_kind=TargetKind.CUSTOM,
        run_id=run_id,
        step_id=step_id,
        actor_user_id=str(_ACTOR_ID),
    )


# --- 测试 -----------------------------------------------------------------


async def test_invoker_emits_start_end_and_returns_ok(
    mock_mcp_server: MockMcpServer,
) -> None:
    """正常路径：显式服务商路由、echo 工具、两个事件都发布。"""
    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    redis = _RecordingRedis()
    audit = _RecordingAuditFactory()
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=None,
        redis_client=redis,  # type: ignore[arg-type]
        audit_session_factory=audit,
    )
    try:
        result = await invoker.invoke(
            explicit_provider="mock",
            tool="echo",
            arguments={"x": 1},
            ctx=_ctx(),
        )
    finally:
        await pool.shutdown()

    assert result.ok is True
    messages = redis.published["run:r1"]
    events = [json.loads(m)["event"] for m in messages]
    assert events == ["mcp.tool.start", "mcp.tool.end"]
    end = json.loads(messages[1])["data"]
    assert end["outcome"] == "ok"
    assert end["error"] is None
    assert end["durationMs"] >= 0
    assert end["runId"] == "r1"
    assert end["stepId"] == "s1"


async def test_invoker_health_gated_raises_when_provider_down(
    mock_mcp_server: MockMcpServer,
) -> None:
    """健康监视器报不可路由 → McpToolFailed，不获取池会话。"""

    class _DownHealth:
        def is_routable(self, provider_id: str) -> bool:
            return False

    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    redis = _RecordingRedis()
    audit = _RecordingAuditFactory()
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=_DownHealth(),  # type: ignore[arg-type]
        redis_client=redis,  # type: ignore[arg-type]
        audit_session_factory=audit,
    )
    try:
        with pytest.raises(McpToolFailed, match="auto-disabled"):
            await invoker.invoke(
                explicit_provider="mock",
                tool="echo",
                arguments={},
                ctx=_ctx(),
            )
    finally:
        await pool.shutdown()

    # 被门禁拦下的调用在 start 事件 / 审计行之*前*就短路。
    assert "run:r1" not in redis.published
    assert audit.rows == []


async def test_invoker_records_audit_row_on_success(
    mock_mcp_server: MockMcpServer,
) -> None:
    """每次成功的 invoke 恰好追加一条 ``mcp.invoke`` AuditLog 行。"""
    from divine_db.models.audit import AuditLog

    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    audit = _RecordingAuditFactory()
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=None,
        redis_client=_RecordingRedis(),  # type: ignore[arg-type]
        audit_session_factory=audit,
    )
    try:
        await invoker.invoke(
            explicit_provider="mock",
            tool="echo",
            arguments={"hello": "world"},
            ctx=_ctx(),
        )
    finally:
        await pool.shutdown()

    assert len(audit.rows) == 1
    row = audit.rows[0]
    assert isinstance(row, AuditLog)
    assert row.workspace_id == "ws"
    assert row.user_id == _ACTOR_ID
    assert row.action == "mcp.invoke"
    assert row.resource_type == "mcp_provider"
    assert row.resource_id == "mock"
    meta = row.metadata_json
    assert isinstance(meta, dict)
    assert meta["tool"] == "echo"
    assert meta["outcome"] == "ok"
    assert meta["run_id"] == "r1"
    assert meta["step_id"] == "s1"
    # arg_hash 是对排序后 JSON 参数做 sha256 的确定值。
    assert isinstance(meta["arg_hash"], str)
    assert len(meta["arg_hash"]) == 64


async def test_invoker_publishes_timeout_event_on_mcp_tool_timeout(
    mock_mcp_server: MockMcpServer,
) -> None:
    """call_tool 期间超时 → 发布 ``mcp.tool.end``，outcome=timeout，并抛出。"""
    # 想靠把 call_timeout_seconds 设得极小，再给模拟服务一个足够大、
    # 使往返不平凡的载荷来强行触发超时。
    # 更省事的做法：直接 monkeypatch 会话的 call_tool 让它抛 McpToolTimeout。
    # 我们用一个自定义 McpPool 子类做到这点，
    # 它产出的会话其 call_tool 已被覆盖。
    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    audit = _RecordingAuditFactory()
    redis = _RecordingRedis()
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=None,
        redis_client=redis,  # type: ignore[arg-type]
        audit_session_factory=audit,
    )

    # 把底层会话类的 call_tool 打补丁成抛 McpToolTimeout
    # —— 这样仍能测到 invoker 的代码路径（路由 + 发布 + 审计 +
    # 重抛），同时跳过真实的 SDK 超时竞态。
    async def _raise_timeout(
        self: Any, tool: str, arguments: dict[str, Any], *, timeout_seconds: float
    ) -> Any:
        raise McpToolTimeout(f"tool {tool} timed out after {timeout_seconds}s")

    from divine_mcp.client import McpSession

    original = McpSession.call_tool
    McpSession.call_tool = _raise_timeout  # type: ignore[method-assign]
    try:
        with pytest.raises(McpToolTimeout):
            await invoker.invoke(
                explicit_provider="mock",
                tool="echo",
                arguments={"x": 1},
                ctx=_ctx(),
            )
    finally:
        McpSession.call_tool = original  # type: ignore[method-assign]
        await pool.shutdown()

    events = [json.loads(m)["event"] for m in redis.published["run:r1"]]
    assert events == ["mcp.tool.start", "mcp.tool.end"]
    end = json.loads(redis.published["run:r1"][1])["data"]
    assert end["outcome"] == "timeout"
    assert end["error"] is not None
    # 失败路径的审计行照样落地。
    assert len(audit.rows) == 1
    assert audit.rows[0].metadata_json["outcome"] == "timeout"


async def test_invoker_publishes_failed_event_on_mcp_tool_failed(
    mock_mcp_server: MockMcpServer,
) -> None:
    """``boom`` 工具返回 isError=true → ``McpToolFailed``，outcome=failed。"""
    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    audit = _RecordingAuditFactory()
    redis = _RecordingRedis()
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=None,
        redis_client=redis,  # type: ignore[arg-type]
        audit_session_factory=audit,
    )
    try:
        with pytest.raises(McpToolFailed):
            await invoker.invoke(
                explicit_provider="mock",
                tool="boom",
                arguments={},
                ctx=_ctx(),
            )
    finally:
        await pool.shutdown()

    events = [json.loads(m)["event"] for m in redis.published["run:r1"]]
    assert events == ["mcp.tool.start", "mcp.tool.end"]
    end = json.loads(redis.published["run:r1"][1])["data"]
    assert end["outcome"] == "failed"
    assert end["error"] is not None
    assert len(audit.rows) == 1
    assert audit.rows[0].metadata_json["outcome"] == "failed"


async def test_invoker_skips_publish_when_no_run_id(
    mock_mcp_server: MockMcpServer,
) -> None:
    """不属于任何 Run 的调用（无 run_id）不得发布 —— 但仍要审计。"""
    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    audit = _RecordingAuditFactory()
    redis = _RecordingRedis()
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=None,
        redis_client=redis,  # type: ignore[arg-type]
        audit_session_factory=audit,
    )
    try:
        result = await invoker.invoke(
            explicit_provider="mock",
            tool="echo",
            arguments={"k": "v"},
            ctx=_ctx(run_id=None, step_id=None),
        )
    finally:
        await pool.shutdown()

    assert result.ok is True
    assert redis.published == {}
    assert len(audit.rows) == 1
    assert audit.rows[0].metadata_json["run_id"] is None


# --- LLM 就绪门禁：``LLM 未校验 => MCP 不可用`` ------------------------------


class _StubLlmSession:
    """只服务 :meth:`LLMConfigRepo.get_active` 的会话桩。"""

    def __init__(self, config: object) -> None:
        self._config = config

    async def scalar(self, _stmt: object) -> object:
        return self._config


def _llm_guard_factory(config_getter: Callable[[], object]) -> object:
    @asynccontextmanager
    async def factory() -> AsyncIterator[_StubLlmSession]:
        yield _StubLlmSession(config_getter())

    return factory


async def _happy_dispatch(invoker: McpInvoker, mock_mcp_server: MockMcpServer) -> None:
    result = await invoker.invoke(
        explicit_provider="mock",
        tool="echo",
        arguments={"text": "ping"},
        ctx=_ctx(run_id=None, step_id=None),
    )
    assert result.ok is True


async def test_invoker_refuses_dispatch_without_llm_ready(
    mock_mcp_server: MockMcpServer,
) -> None:
    """无生效配置：门禁在路由、取池、发事件之*前*就拒绝。"""
    from divine_mcp.invoker import build_llm_ready_guard

    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    redis = _RecordingRedis()
    audit = _RecordingAuditFactory()
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=None,
        redis_client=redis,
        audit_session_factory=audit,
        llm_ready_guard=build_llm_ready_guard(_llm_guard_factory(lambda: None)),
    )
    with pytest.raises(McpToolFailed, match="LLM_NOT_READY"):
        await invoker.invoke(
            explicit_provider="mock", tool="echo", arguments={}, ctx=_ctx(run_id=None)
        )
    # 什么都没被分发、发布或审计：该调用从未越过门禁。
    assert redis.published == {}
    assert audit.rows == []
    await pool.shutdown()


async def test_invoker_refuses_unvalidated_llm(
    mock_mcp_server: MockMcpServer,
) -> None:
    """保存过但从未校验的凭证不是连通性的证明。"""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from divine_mcp.invoker import build_llm_ready_guard

    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    unvalidated = SimpleNamespace(last_validated_at=None, provider="custom")
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=None,
        redis_client=_RecordingRedis(),
        audit_session_factory=_RecordingAuditFactory(),
        llm_ready_guard=build_llm_ready_guard(_llm_guard_factory(lambda: unvalidated)),
    )
    with pytest.raises(McpToolFailed, match="LLM_NOT_READY"):
        await invoker.invoke(
            explicit_provider="mock", tool="echo", arguments={}, ctx=_ctx(run_id=None)
        )
    assert unvalidated.last_validated_at is None
    _ = datetime.now(tz=UTC)  # 让导入对下面的已校验用例保持诚实
    await pool.shutdown()


async def test_invoker_dispatches_when_llm_ready(
    mock_mcp_server: MockMcpServer,
) -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from divine_mcp.invoker import build_llm_ready_guard

    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    ready = SimpleNamespace(last_validated_at=datetime.now(tz=UTC), provider="custom")
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=None,
        redis_client=_RecordingRedis(),
        audit_session_factory=_RecordingAuditFactory(),
        llm_ready_guard=build_llm_ready_guard(_llm_guard_factory(lambda: ready)),
    )
    await _happy_dispatch(invoker, mock_mcp_server)
    await pool.shutdown()


async def test_guard_is_reevaluated_on_every_invoke(
    mock_mcp_server: MockMcpServer,
) -> None:
    """飞行中断连会拒绝同一 invoker + 池上的下一次调用。

    来自此前就绪窗口的池化 MCP 会话，在工作区 LLM 断开之后
    不得仍然可执行。

    """
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from divine_mcp.invoker import build_llm_ready_guard

    reg = _registry_with("mock", _mock_cfg(mock_mcp_server.command))
    pool = McpPool()
    state: dict[str, object] = {
        "config": SimpleNamespace(last_validated_at=datetime.now(tz=UTC), provider="custom")
    }
    invoker = McpInvoker(
        registry=reg,
        pool=pool,
        health=None,
        redis_client=_RecordingRedis(),
        audit_session_factory=_RecordingAuditFactory(),
        llm_ready_guard=build_llm_ready_guard(_llm_guard_factory(lambda: state["config"])),
    )
    await _happy_dispatch(invoker, mock_mcp_server)

    # LLM 已断开 → 陈旧的池化会话对下一次调用必须是死的。
    state["config"] = None
    with pytest.raises(McpToolFailed, match="LLM_NOT_READY"):
        await invoker.invoke(
            explicit_provider="mock", tool="echo", arguments={}, ctx=_ctx(run_id=None)
        )
    await pool.shutdown()
