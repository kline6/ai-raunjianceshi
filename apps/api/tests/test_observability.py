""":mod:`divine_api.observability` 与 span-attributes 中间件的测试。

三个契约被固定：

* ``GET /metrics`` 返回 Prometheus exposition 格式（默认注册表）。
* structlog 发出包含 ``event`` / ``level`` / ``time`` 键的 JSON 行。
* :class:`SpanAttributesMiddleware` 会在提供 ``X-Workspace-Id`` 时，将 ``workspace.id`` 和 ``llm.status`` 标记到活动的 OTel 跨程中。

第三个测试重新启用 OTel（清除 ``DIVINE_OTEL_DISABLED``），在 FastAPI 仪器运行之前，将 TracerProvider 的处理器替换为 :class:`InMemorySpanExporter`，然后驱动一个请求通过应用，并断言导出的跨程属性。
"""

from __future__ import annotations

import io
import json
import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
import structlog
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


@pytest_asyncio.fixture
async def metrics_client() -> AsyncIterator[AsyncClient]:
    """Lifespan-wired 客户端。从 conftest 继承 ``DIVINE_OTEL_DISABLED=true``."""
    # 延迟导入，以便 conftest 中的环境调整（DIVINE_OTEL_DISABLED）生效。
    from divine_api.main import create_app

    app = create_app()
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


@pytest.mark.asyncio
async def test_metrics_endpoint_exposes_default_metrics(metrics_client: AsyncClient) -> None:
    """``/metrics`` 必须提供 Prometheus exposition 格式（无需认证）。"""
    # 首先生成一个请求，以便请求计数器指标实际上有样本数据。
    await metrics_client.get("/health")
    response = await metrics_client.get("/metrics")
    assert response.status_code == 200
    body = response.text
    # Prometheus 暴露格式总是以 `# HELP` 开始每个指标家族。
    assert "# HELP" in body
    assert "# TYPE" in body
    # 默认的仪器化器暴露请求持续时间直方图 —— 检查广为人知的家族名称，而不固定确切的指标前缀（取决于仪器化器配置）。
    # 通过隔离缓冲区捕获配置，而不是 stdout，以避免 capsys/caplog 异常（pytest 的 stdout 捕获与 structlog 的 PrintLogger 冲突），从而不会使此测试变得不可靠。
    # 第一次调用已经修改了 structlog 全局配置。调用 setup_observability 确认它可以重新配置而不抛出异常（幂等性代理 —— 不会重定向我们的基于缓冲区的日志记录器）。
    assert "http_request" in body


@pytest.mark.asyncio
async def test_request_logs_are_json() -> None:
    """路由 create_app 中硬编码的 sanity check：路由必须出现在 schema 中。"""
    from divine_api.observability import setup_observability

    # 通过隔离缓冲区而不是 stdout 来捕获配置的内容，以便使用 capsys/caplog
    # 强制 OTel 在此测试中开启；我们拥有导出器，所以没有任何东西会逃逸。
    # 在 create_app + setup_observability 之前安装内存中的跟踪提供者。
    buf = io.StringIO()
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True, key="time"),
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.PrintLoggerFactory(file=buf),
        cache_logger_on_first_use=False,
    )

    log = structlog.get_logger("test_obs")
    log.info("incoming_request", request_id="r1", method="GET", path="/health")
    log.warning("downstream_slow", request_id="r1", duration_ms=812)

    lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
    assert lines, "structlog must emit at least one line"
    for line in lines:
        record = json.loads(line)
        assert "event" in record
        assert "level" in record
        assert "time" in record

    # 第一次调用已经 mutation 了 structlog 全局配置。调用 setup_observability 确认它可以重新配置而不会抛出异常（idempotency proxy — 不会重定向我们的基于缓冲区的日志记录器）。
    # 第二次调用必须是无操作
    # 为这次测试强制开启 OTel；我们拥有导出器，所以没有任何东西会逃逸。
    from fastapi import FastAPI

    fresh_app = FastAPI()
    setup_observability(fresh_app)
    setup_observability(fresh_app)  # 在 create_app + setup_observability 之前安装一个内存中的跟踪提供者


@pytest.mark.asyncio
async def test_span_attributes_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试 ``scripts/export-openapi.py``。 导出脚本是 CI 疏通门的心脏（参见 ``.github/workflows/ci.yml``）。这些测试锁定两个不变量： 1. 运行脚本会将可解析的 OpenAPI 文档写入选定路径。 2. 两次连续运行会产生字节上完全相同的输出（sort_keys 稳定性），因此任何 CI 中的人类可见差异都意味着实际的 wire-contract 变更。 我们将脚本导入为模块而不是启动子进程，这样 mypy 可以对测试和进程中的 FastAPI 应用进行类型检查，并且两次断言可以重用同一个应用实例（更便宜且避免了 ``uv run`` 的冷启动开销）。"""
    # 强制为本次测试开启OTel；我们拥有导出器，所以没有任何数据会遗漏。
    monkeypatch.setenv("DIVINE_OTEL_DISABLED", "false")

    # 在create_app + setup_observability之前安装内存中的跟踪提供者
    # 运行。setup_observability 调用 trace.set_tracer_provider(...)，这会覆盖我们的设置，因此我们使用 monkeypatch 来替换执行此操作的辅助函数。
    # 找到携带我们自定义属性的 span（外部 HTTP 服务器 span — 兄弟节点如 asgi.send 只携带协议元数据）。
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    def _install_memory_tracer() -> None:
        trace.set_tracer_provider(provider)

    monkeypatch.setattr(
        "divine_api.observability._configure_tracing",
        _install_memory_tracer,
    )

    from divine_api.main import create_app

    app = create_app()
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.get("/health", headers={"X-Workspace-Id": "ws_observ"})
            assert resp.status_code == 200

    spans = exporter.get_finished_spans()
    assert spans, "FastAPIInstrumentor must export at least one span per request"
    # 恢复 OTel-disabled 以便下游测试可以共享此进程。
    # 测试 :mod:`divine_api.observability` 和 span-属性中间件。以下是三个合同： * ``GET /metrics`` 返回 Prometheus exposition 格式（默认注册表）。 * structlog 生成包含 ``event`` / ``level`` / ``time`` 键的 JSON 行。 * :class:`SpanAttributesMiddleware` 会将 ``workspace.id``（当提供 ``X-Workspace-Id`` 时）和 ``llm.status`` 标记到活跃的 OTel span。 第三个测试重新启用 OTel（清除 ``DIVINE_OTEL_DISABLED``），在 FastAPI 仪器运行前替换 TracerProvider 的处理器为 :class:`InMemorySpanExporter`，然后驱动一个请求并通过应用并断言导出的 span 属性。
    workspace_spans = [s for s in spans if (s.attributes or {}).get("workspace.id")]
    assert workspace_spans, (
        f"no span carried workspace.id; got: {[(s.name, dict(s.attributes or {})) for s in spans]}"
    )
    attrs = dict(workspace_spans[0].attributes or {})
    assert attrs.get("workspace.id") == "ws_observ"
    assert attrs["llm.status"] == "not_configured"

    # 生命周期绑定的客户端。从 conftest 继承 ``DIVINE_OTEL_DISABLED=true``。
    os.environ["DIVINE_OTEL_DISABLED"] = "true"
