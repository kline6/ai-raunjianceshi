"""ARQ worker 的 OpenTelemetry + structlog 接线。

精神上镜像 :mod:`divine_api.observability`（一条 stdout JSON 流、OTLP
trace 发往 ``OTEL_EXPORTER_OTLP_ENDPOINT``），但省掉了 FastAPI / Prometheus /
SQLAlchemy 那部分 —— worker 不提供 HTTP，而我们在创建 engine 的地方
（:mod:`divine_runner.worker` 的启动钩子里）对 SQLAlchemy 做埋点，
而不是在进程初始化时。

幂等性：
  重复调用 :func:`setup_observability` 通过模块级
  ``_setup_done`` 标志变为空操作 —— 与 API 侧相同的守卫模式，使重复
  导入 worker 模块的测试套件不会泄漏 BatchSpanProcessor 线程。

退出开关：
  ``DIVINE_OTEL_DISABLED=true``（或 ``1`` / ``yes``）会跳过 OTel TracerProvider
  的安装。JSON 日志仍会配置。
"""

from __future__ import annotations

import logging
import os
import sys

import structlog
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from divine_runner import __version__

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_setup_done = False


def _is_disabled() -> bool:
    """当 ``DIVINE_OTEL_DISABLED`` 被设为真值时返回 True。"""
    return os.getenv("DIVINE_OTEL_DISABLED", "").strip().lower() in _TRUTHY


def _configure_structlog() -> None:
    """把 :mod:`structlog` 配置为 stdout 输出 JSON 的日志。

    流水线与 API 侧一致（``level`` / ``time`` / ``event`` 键），使日志
    采集器可以把 worker 与 API 的日志汇到同一个聚合器，而无需
    按服务做 schema 分支。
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

    # 把标准库 root logger 也导到同一个 stdout 流，使 ARQ / SQLAlchemy
    # 的日志行与 structlog 的输出落在同一处（整个容器只有一条流
    # 交给日志采集器）。
    root = logging.getLogger()
    if not any(
        isinstance(h, logging.StreamHandler) and getattr(h, "stream", None) is sys.stdout
        for h in root.handlers
    ):
        handler = logging.StreamHandler(stream=sys.stdout)
        handler.setLevel(logging.INFO)
        root.addHandler(handler)


def _configure_tracing() -> None:
    """一次性安装全局 :class:`TracerProvider` + OTLP exporter。

    重复调用会每次泄漏一个 BatchSpanProcessor 线程 ——
    :func:`setup_observability` 里的模块级 ``_setup_done`` 标志已经
    守住了这一点，因此这里不再加第二道守卫。
    """
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318").rstrip("/")
    traces_endpoint = endpoint if endpoint.endswith("/v1/traces") else f"{endpoint}/v1/traces"
    resource = Resource.create(
        {
            "service.name": os.getenv("OTEL_SERVICE_NAME", "divine-runner"),
            "service.version": __version__,
        }
    )
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=traces_endpoint)
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)


def setup_observability() -> None:
    """为 worker 接上 structlog JSON +（可选的）OpenTelemetry 链路追踪。

    始终生效：
      * 每次调用都会配置 structlog 的 JSON 渲染器（开销小、幂等）。

    OTel（``DIVINE_OTEL_DISABLED`` 为真值时跳过）：
      * 全局 TracerProvider + OTLP/HTTP exporter。

    重复调用通过模块级 ``_setup_done`` 标志变为空操作。
    """
    global _setup_done
    if _setup_done:
        return

    _configure_structlog()
    if not _is_disabled():
        _configure_tracing()

    _setup_done = True


def get_tracer() -> trace.Tracer:
    """返回一个绑定到 worker 埋点作用域的 tracer。

    任务处理器用它来开 span，并标注 ``job.id`` / ``job.queue``
    / ``run.id``，使同一条 trace 能连回入队该 run 的那个 API span。
    """
    return trace.get_tracer("divine_runner", __version__)
