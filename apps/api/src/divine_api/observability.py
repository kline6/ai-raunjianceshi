"""OpenTelemetry + Prometheus + structlog 接线。

单一入口 :func:`setup_observability`，它负责：

* 配置全局 :class:`TracerProvider`，把 OTLP/HTTP span 导出到
  ``OTEL_EXPORTER_OTLP_ENDPOINT``（默认 ``http://localhost:4318``）；
* 自动埋点 FastAPI、SQLAlchemy（经引擎的 ``sync_engine``）、httpx
  与 asyncpg；
* 通过 ``prometheus_fastapi_instrumentator`` 挂载 Prometheus ``/metrics``
  路由（默认注册表、无需认证）；
* 配置 :mod:`structlog`，向 stdout 输出 JSON 行，含 ``time`` /
  ``level`` / ``event`` 键（便于日志采集器扇出到任意聚合器）。

幂等性：
  当 ``app.state.otel_setup`` 为真值时函数提前返回。这防止在同一进程内
  重建 FastAPI 应用（测试套件、热重载）时重复埋点——否则 OTel
  埋点器会抛错，且 Prometheus 收集器会被重复注册。

关闭开关：
  设置 ``DIVINE_OTEL_DISABLED=true``（或 ``1`` / ``yes``）会跳过**全部** OTel
  埋点，但仍挂载 ``/metrics`` 并配置 JSON 日志——让测试保持快速，
  并避免 BatchSpanProcessor 在关闭时试图刷向不可达的
  collector。
"""

from __future__ import annotations

import logging
import os
import sys
from typing import TYPE_CHECKING

import structlog
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_fastapi_instrumentator import Instrumentator

from divine_api import __version__

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncEngine


_TRUTHY = frozenset({"1", "true", "yes", "on"})


def _is_disabled() -> bool:
    """当 ``DIVINE_OTEL_DISABLED`` 被设为真值时返回 True。"""
    return os.getenv("DIVINE_OTEL_DISABLED", "").strip().lower() in _TRUTHY


def _configure_structlog() -> None:
    """为 JSON-on-stdout 日志配置 :mod:`structlog`。

    处理管道：
      * ``add_log_level`` → 注入 ``level``（``info`` / ``error`` / ...）；
      * ``TimeStamper(fmt="iso", utc=True, key="time")`` → ISO-8601 的 ``time``；
      * ``JSONRenderer()`` → 最终 ``str`` 行。

    stdlib ``logging`` 的根 logger 也接到 stdout 上的普通 ``StreamHandler``，
    使任何非 structlog 的 logger（uvicorn / sqlalchemy / fastapi）仍流入
    同一汇聚点，并被平台日志采集器捕获。
    """
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True, key="time"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=False,
    )

    # 把 stdlib 根 logger 也导入同一个 stdout 流，使任何
    # uvicorn / sqlalchemy 日志都落在 structlog 输出旁边（对容器日志
    # 采集器而言就是一个日志流）。
    root = logging.getLogger()
    if not any(
        isinstance(h, logging.StreamHandler) and getattr(h, "stream", None) is sys.stdout
        for h in root.handlers
    ):
        handler = logging.StreamHandler(stream=sys.stdout)
        handler.setLevel(logging.INFO)
        root.addHandler(handler)


def _configure_tracing() -> None:
    """安装全局 :class:`TracerProvider` + OTLP 导出器，只装一次。

    在同一进程里重复安装 TracerProvider 本身无害（OTel 只是
    替换全局对象），但 BatchSpanProcessor 每次调用会泄漏一个线程——
    :func:`setup_observability` 已防止重复调用，因此这里
    不再加第二道守卫。
    """
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318").rstrip("/")
    traces_endpoint = endpoint if endpoint.endswith("/v1/traces") else f"{endpoint}/v1/traces"
    resource = Resource.create(
        {
            "service.name": os.getenv("OTEL_SERVICE_NAME", "divine-api"),
            "service.version": __version__,
        }
    )
    provider = TracerProvider(resource=resource)
    # HTTP/protobuf——与 localhost:4318（OTel Collector 默认端口）配合。
    exporter = OTLPSpanExporter(endpoint=traces_endpoint)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)


def setup_observability(app: FastAPI, *, engine: AsyncEngine | None = None) -> None:
    """把 OpenTelemetry 追踪 + Prometheus 指标 + structlog 接到 ``app`` 上。

    始终启用：
      * 每次调用都配置 structlog JSON 渲染器（开销小、幂等）；
      * 暴露 Prometheus ``/metrics``（默认注册表，``include_in_schema=False``
        使其不出现在公开的 OpenAPI 文档中）。

    OTel（``DIVINE_OTEL_DISABLED`` 为真时跳过）：
      * 全局 TracerProvider + OTLP/HTTP 导出器；
      * FastAPI / SQLAlchemy（``engine.sync_engine``）/ httpx / asyncpg
        埋点器。

    当 ``app.state.otel_setup`` 为真值时函数提前返回——重复
    调用（例如测试重建应用）是无操作。
    """
    if getattr(app.state, "otel_setup", False):
        return

    _configure_structlog()

    if not _is_disabled():
        _configure_tracing()
        FastAPIInstrumentor.instrument_app(app)
        if engine is not None:
            # OTel 的 SQLAlchemy 埋点器绑定在**同步**引擎上；异步
            # 引擎通过 ``.sync_engine`` 暴露它。
            SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine)
        HTTPXClientInstrumentor().instrument()
        # AsyncPGInstrumentor.__init__ 在 opentelemetry-instrumentation-asyncpg 中没有类型标注；
        # 该调用在运行时是安全的——在此压掉 mypy 的无类型调用告警，使其余
        # 代码库保持严格的类型检查。
        AsyncPGInstrumentor().instrument()  # type: ignore[no-untyped-call]

    # Prometheus 默认指标（http_requests_total、http_request_duration_seconds 等）。
    # 放在 OTel 关闭分支之外，使 /metrics 始终可抓取，
    # 即使在 OTel 关闭的测试中也是如此。
    Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

    app.state.otel_setup = True
