"""FastAPI 应用工厂。"""

import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from divine_api import __version__
from divine_api.capabilities import build_base_capabilities
from divine_api.middleware.audit import AuditContextMiddleware
from divine_api.middleware.observability import SpanAttributesMiddleware
from divine_api.middleware.ratelimit import (
    RouterAwareSlowAPIMiddleware,
    build_limiter,
    iter_flattened_routes,
)
from divine_api.observability import setup_observability
from divine_api.settings import Settings, get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """应用启动 / 关闭钩子。

    构造那份不可变的 ZERO 基线
    :class:`~divine_shared.schemas.capabilities.Capabilities`，且只构造一次，
    然后挂到 ``app.state.capabilities`` 上。LLM / embeddings 由用户在 Web UI
    按工作区配置，因此该基线不需要任何环境变量，也不会因为分层配置不当而启动失败。
    同时记录 ``app.state.started_at``，供 ``/capabilities/health`` 计算运行时长。

    若引导路径已把某个兼容 Redis 的客户端预先接到 ``app.state.ws_redis``，
    这里同时启动 WebSocket 连接管理器（:mod:`divine_api.ws.manager`）。
    测试注入 ``fakeredis.aioredis.FakeRedis``；生产从 ``DIVINE_REDIS_URL``
    接真实的 :class:`redis.asyncio.Redis`。
    """
    from divine_shared.domain.enums import IntegrationKind

    from divine_api.integrations.jira_adapter import _IdentityCrypto
    from divine_api.integrations.registry import adapter_registry, notifier_factories
    from divine_api.integrations.slack_adapter import SlackAdapter
    from divine_api.services.file_storage import is_internal_s3_endpoint
    from divine_api.ws.manager import WsConnectionManager

    if not getattr(app.state, "settings", None):
        app.state.settings = get_settings()
    app.state.started_at = time.monotonic()
    app.state.capabilities = build_base_capabilities()

    settings = app.state.settings
    use_gateway = settings.s3_force_gateway or (
        not settings.s3_public_endpoint and is_internal_s3_endpoint(settings.s3_endpoint)
    )
    delivery_mode = "gateway" if use_gateway else "presign"
    structlog.get_logger(__name__).info(
        "artifact_delivery.startup",
        mode=delivery_mode,
        s3_endpoint=settings.s3_endpoint,
        s3_public_endpoint=settings.s3_public_endpoint,
        force_gateway=settings.s3_force_gateway,
    )
    if settings.auth_secret == "dev-secret-change-me" and settings.mode != "local":
        structlog.get_logger(__name__).warning(
            "security.default_auth_secret",
            detail="DIVINE_AUTH_SECRET is using default insecure value; configure a unique secret in production",
        )

    if app.state.settings.database_url.startswith("sqlite"):
        from divine_db.bootstrap import create_local_schema

        from divine_api.auth.db import engine

        await create_local_schema(engine)

    if app.state.settings.superadmin_email and app.state.settings.superadmin_password:
        from divine_api.auth.db import async_session_maker
        from divine_api.services.bootstrap import bootstrap_first_install_superadmin

        async with async_session_maker() as session:
            created = await bootstrap_first_install_superadmin(session, app.state.settings)
            if created:
                await session.commit()

    # 缺陷跟踪适配器注册表（M1d-11）。该单例在
    # import 期构造；lifespan 只把它挂到 ``app.state`` 上，使请求处理器
    # 能通过 ``request.app.state.adapter_registry``（或 :mod:`divine_api.deps.integrations`
    # 里的 ``get_adapter_registry`` 依赖辅助函数）取到它。
    # PR-12..15 通过在本行下方追加 ``adapter_registry.register(...)``
    # 来注册具体适配器（Jira / Linear / GitHub / Slack）。
    app.state.adapter_registry = adapter_registry

    # 缺陷跟踪适配器**工厂**注册表（M1d-12..15）。具体适配器
    # （JiraAdapter、LinearAdapter、GitHubAdapter 等）各自携带按 :class:`Integration`
    # 记录区分的状态（workspace_id、解密后的凭证、App installation id），因此
    # ``IntegrationService.sync_external`` 的调用点每次请求新建一个实例，
    # 而不是往 M1d-11 的 ``adapter_registry`` 上注册单例。
    # ``app.state.adapter_factories`` 映射
    # :class:`IntegrationKind` → 为给定 ``Integration`` 记录构造适配器的可调用对象。
    # 在此接线，使请求处理器能通过
    # ``request.app.state.adapter_factories[kind]`` 取到工厂，而不必
    # 直接触碰模块级状态。
    app.state.adapter_factories = _build_adapter_factories()
    # 默认的加密接缝——``EncryptedBytes`` 在读取时已返回明文，
    # 因此生产路径使用恒等可调用对象。切换到 KMS 支撑的加密实现
    # 无需改动适配器代码。
    app.state.integration_crypto = _IdentityCrypto()

    # 通知适配器工厂映射（M1d-15）。通知适配器按集成记录逐个构造
    # （每条记录自带 webhook 密钥），因此该映射存的是可调用对象
    # 而非单例。Slack 工厂用集成记录
    # 加上共享的 httpx 客户端构造
    # :class:`~divine_api.integrations.slack_adapter.SlackAdapter`。
    notifier_factories[IntegrationKind.SLACK] = SlackAdapter
    app.state.notifier_factories = notifier_factories

    ws_manager: WsConnectionManager | None = None
    ws_redis = getattr(app.state, "ws_redis", None)
    if ws_redis is None:
        ws_redis = _build_default_ws_redis()
        if ws_redis is not None:
            app.state.ws_redis = ws_redis
    if ws_redis is not None:
        # ``ws_redis`` 按 ``object`` 做鸭子类型，使 :mod:`redis.asyncio` 不进入
        # CLI 入口的 import 路径。测试注入 ``fakeredis``
        # （``redis.asyncio.client.Redis`` 的子类），生产注入真实的
        # ``Redis``——两者都满足 WsConnectionManager 的运行时用法。
        ws_manager = WsConnectionManager(ws_redis)  # type: ignore[arg-type]
        await ws_manager.start()
        app.state.ws_manager = ws_manager
    try:
        yield
    finally:
        if ws_manager is not None:
            await ws_manager.stop()


def create_app(settings: Settings | None = None) -> FastAPI:
    """构造 FastAPI 应用。纯工厂——import 期无副作用。"""
    from divine_api.auth.router import router as auth_router
    from divine_api.routers.admin_users import router as admin_users_router
    from divine_api.routers.agent_chat import router as agent_chat_router
    from divine_api.routers.agent_plugins import router as agent_plugins_router
    from divine_api.routers.analytics import router as analytics_router
    from divine_api.routers.api_keys import router as api_keys_router
    from divine_api.routers.audit_logs import router as audit_logs_router
    from divine_api.routers.auth_me import router as auth_me_router
    from divine_api.routers.autonomy import router as autonomy_router
    from divine_api.routers.capabilities import router as capabilities_router
    from divine_api.routers.cost import router as cost_router
    from divine_api.routers.defects import router as defects_router
    from divine_api.routers.documents import router as documents_router
    from divine_api.routers.eval_runs import router as eval_runs_router
    from divine_api.routers.exports import router as exports_router
    from divine_api.routers.files import router as files_router
    from divine_api.routers.generators import router as generators_router
    from divine_api.routers.inbox import router as inbox_router
    from divine_api.routers.ingest import router as ingest_router
    from divine_api.routers.integrations import router as integrations_router
    from divine_api.routers.invitations import router as invitations_router
    from divine_api.routers.llm_config import router as llm_config_router
    from divine_api.routers.llm_proxy import router as llm_proxy_router
    from divine_api.routers.mcp_providers import router as mcp_providers_router
    from divine_api.routers.plugins import router as plugins_router
    from divine_api.routers.projects import router as projects_router
    from divine_api.routers.prompts import router as prompts_router
    from divine_api.routers.requirements import requirements_router, traceability_router
    from divine_api.routers.runs import router as runs_router
    from divine_api.routers.suites import router as suites_router
    from divine_api.routers.test_cases import router as test_cases_router
    from divine_api.routers.test_strategies import router as test_strategies_router
    from divine_api.routers.variables import router as variables_router
    from divine_api.routers.webhooks import router as webhooks_router
    from divine_api.routers.workspaces import router as workspaces_router
    from divine_api.routers.ws import router as ws_router

    resolved = settings or get_settings()

    # 同源托管时 /docs 是控制台“文档与规格”的深链接。纯 API 启动保留原入口。
    web_dist = os.environ.get("DIVINE_WEB_DIST", "").strip()
    serve_web = bool(web_dist) and (Path(web_dist) / "index.html").is_file()
    swagger_path = "/api/docs" if serve_web else "/docs"
    app = FastAPI(
        title="Divine API",
        version=__version__,
        docs_url=swagger_path,
        swagger_ui_oauth2_redirect_url=f"{swagger_path}/oauth2-redirect",
        redoc_url=None,
        lifespan=lifespan,
    )
    if settings is not None:
        app.state.settings = settings

    # 限流器：按受众分桶（Bearer / cookie / IP），默认 600/分钟。
    # 挂到 app.state 上，供 SlowAPIMiddleware 与 429 处理器读取。
    # 受众键的契约见 divine_api.middleware.ratelimit。
    app.state.limiter = build_limiter()

    def _ratelimit_exceeded(request: Request, exc: Exception) -> Response:
        """把 slowapi 的带类型处理器适配成 Starlette 的 ``(Request, Exception)`` 形态。"""
        assert isinstance(exc, RateLimitExceeded)  # 为 mypy strict 做类型收窄
        return _rate_limit_exceeded_handler(request, exc)

    app.add_exception_handler(RateLimitExceeded, _ratelimit_exceeded)

    # 顺序很重要——Starlette 把 ``add_middleware`` 调用由内向外包裹：
    # 后加入的成为最外层。目标请求流为：
    #     CORS → FastAPIInstrumentor（OTel）→ SlowAPIMiddleware
    #         → AuditContextMiddleware → SpanAttributesMiddleware → 处理器。
    #
    # SpanAttributesMiddleware 必须跑在 AuditContextMiddleware 填好
    # ContextVar 之后，且位于 OTel span 内部，这样 ``set_attributes`` 才落到
    # 正确的 span 上——因此先加 SpanAttributesMiddleware（最内层），再加
    # AuditContextMiddleware，最后加 SlowAPIMiddleware。下面的
    # ``setup_observability()`` 负责安装 FastAPI instrumentor。``CORSMiddleware`` 最后加
    # （最外层），使 OPTIONS 预检在限流器看到之前就短路返回（Issue I2）。
    # 看到它们（Issue I2）。
    app.add_middleware(SpanAttributesMiddleware, fastapi_app=app)
    # 绑定每请求的审计归属信息（ip/ua/workspace），使全局
    # SQLAlchemy after_flush 监听器能写出 AuditLog 记录。
    app.add_middleware(AuditContextMiddleware)
    # 执行按受众的限流（docs/API.md §5）。读取 app.state.limiter，
    # 在桶耗尽时以 429 + Retry-After 短路返回。豁免
    # 路由（``/health``、``/metrics``、``/openapi.json``、``/docs``、
    # ``/capabilities/health``）由下面的 :func:`_exempt_anonymous_routes`
    # 接线——契约见 :mod:`divine_api.middleware.ratelimit`。
    app.add_middleware(RouterAwareSlowAPIMiddleware)

    @app.get("/health", tags=["meta"])
    async def health() -> dict[str, str]:
        """存活探针——不触碰 DB / Redis。"""
        return {"status": "ok", "service": "api", "version": __version__}

    # 把存活探针从限流器中豁免，使 Kubernetes 探针 /
    # 可用性监控不与公共流量共用匿名 IP 桶
    # （Issue I1）。我们直接注册处理器名，而不是用
    # ``@limiter.exempt`` 装饰器——效果相同（slowapi 的 exempt
    # 装饰器唯一的副作用就是 ``_exempt_routes.add(name)``），但能保住
    # 处理器的带类型签名，便于 mypy strict。
    app.state.limiter._exempt_routes.add(f"{health.__module__}.{health.__name__}")

    app.include_router(capabilities_router)
    app.include_router(auth_router)
    app.include_router(admin_users_router)
    app.include_router(auth_me_router)
    app.include_router(invitations_router)
    app.include_router(workspaces_router)
    app.include_router(projects_router)
    app.include_router(suites_router)
    app.include_router(test_cases_router)
    app.include_router(test_strategies_router)
    app.include_router(ingest_router)
    app.include_router(files_router)
    app.include_router(requirements_router)
    app.include_router(traceability_router)
    app.include_router(runs_router)
    app.include_router(exports_router)
    app.include_router(defects_router)
    app.include_router(integrations_router)
    app.include_router(documents_router)
    app.include_router(eval_runs_router)
    app.include_router(analytics_router)
    app.include_router(api_keys_router)
    app.include_router(audit_logs_router)
    app.include_router(inbox_router)
    app.include_router(mcp_providers_router)
    app.include_router(llm_config_router)
    app.include_router(autonomy_router)
    app.include_router(cost_router)
    app.include_router(agent_chat_router)
    app.include_router(llm_proxy_router)
    app.include_router(prompts_router)
    app.include_router(generators_router)
    app.include_router(agent_plugins_router)
    app.include_router(plugins_router)
    app.include_router(webhooks_router)
    app.include_router(variables_router)
    # WebSocket 网关——挂到根路径（不是 /api/v1），使路径保持为
    # ``GET /ws?token=...``。CORS 预检不作用于 WebSocket 升级；
    # 跨域约束放在 JWT 校验里（Task 14）。
    app.include_router(ws_router)

    # 可观测性接线在 CORS 之前，以便：
    #     1. FastAPIInstrumentor 能看到每个非预检请求（CORS 会在追踪前短路
    #           OPTIONS——可以接受，预检不携带应用载荷）。
    #     2. Prometheus 的 `/metrics` 路由追加在所有真实路由之后（路由表
    #           顺序干净）。
    # 当 DIVINE_OTEL_DISABLED=true 时自动跳过；靠
    # `app.state.otel_setup` 守卫实现幂等。
    from divine_api.auth.db import engine as auth_engine

    setup_observability(app, engine=auth_engine)

    # 在 ``setup_observability`` **之后**再豁免匿名 / 探针路由
    # （``/openapi.json``、``/docs``、``/metrics``、``/capabilities/health``），
    # 以确保 ``/metrics`` 路由已经存在。``/health`` 已通过上面
    # 内联处理器上的 ``@limiter.exempt`` 装饰器豁免。
    _exempt_anonymous_routes(app)

    # CORS 最后添加，使其成为最外层中间件（Starlette 后进先出）。
    # 于是 OPTIONS 预检在 SlowAPIMiddleware 看到它们之前就短路返回——
    # 否则每次预检都会消耗匿名 IP 桶的一个名额
    # （Issue I2）。
    cors_origins = [resolved.web_url]
    if resolved.mode == "local" or os.environ.get("ENV") != "production":
        for dev_origin in (
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
            "http://127.0.0.1:3000",
        ):
            if dev_origin not in cors_origins:
                cors_origins.append(dev_origin)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 本地打包：把构建好的 Web 控制台作为 SPA 提供。最后挂载，使
    # /api/* 与 /auth/* 路由先匹配；兜底路由只处理
    # 前端路由。服务端模式下无操作（Web 单独提供）。环境变量：
    if serve_web:
        from fastapi.staticfiles import StaticFiles
        from starlette.exceptions import HTTPException as StarletteHTTPException
        from starlette.types import Scope

        # 属于上面各路由器的前缀。请求落到本挂载点说明没有
        # 路由匹配——在本地打包场景下，这几乎总意味着 API 与
        # 控制台来自不同版本。此时要明说，而不是
        # 让 StaticFiles 返回 index.html（GET）或 405（POST）——
        # 尤其那个 405 会被误读成某个根本不存在路由的方法 Bug。
        _API_PREFIXES = ("api/", "auth/", "ws/")

        class _SpaStaticFiles(StaticFiles):
            """未知路径回落到 index.html 的 StaticFiles（用于 SPA 深链接）。"""

            async def get_response(self, path: str, scope: Scope) -> Response:
                if path.replace(chr(92), "/").startswith(_API_PREFIXES):
                    raise StarletteHTTPException(
                        status_code=404,
                        detail=(
                            f"No API route matches /{path}. If the dashboard just called "
                            "this, the running API is older than the web bundle it serves."
                        ),
                    )
                try:
                    return await super().get_response(path, scope)
                except StarletteHTTPException as exc:
                    if exc.status_code == 404:
                        return await super().get_response("index.html", scope)
                    raise

        app.mount("/", _SpaStaticFiles(directory=web_dist, html=True), name="web")

    return app


def _exempt_anonymous_routes(app: FastAPI) -> None:
    """把库注册的匿名路由标记为限流豁免（Issue I1）。

    ``slowapi`` 的 :meth:`Limiter.exempt` 装饰器通过把处理器的
    ``<module>.<qualname>`` 加入 ``Limiter._exempt_routes`` 生效；中间件随后
    跳过任何解析到的处理器命中该集合的请求。我们无法给
    库注册的处理器加装饰器（FastAPI 自动生成的 ``/openapi.json`` +
    Swagger UI、Prometheus 的 ``/metrics``），因此在接线完成后遍历
    ``app.routes``，直接插入它们的处理器名。

    被豁免的端点：
      * ``/openapi.json``——约 75KB；否则每次文档 / SDK 重新生成
        都会消耗匿名桶。
      * ``app.docs_url``——Swagger UI 外壳；与 ``/openapi.json`` 同样的 DoS 面。
      * ``/metrics``——Prometheus 抓取目标；没有本豁免时，抓取器（每 15-30 秒）
        会与公共流量共用匿名 IP 桶。
      * ``/capabilities/health``——公开的 k8s 就绪探针；定义在
        :mod:`divine_api.routers.capabilities` 中，其路由器在多次
        ``create_app`` 调用间共享，因此我们在此按应用实例豁免，
        而不是在 import 期豁免。
    """
    exempt_paths = {"/openapi.json", "/metrics", "/capabilities/health"}
    if app.docs_url:
        exempt_paths.add(app.docs_url)
    limiter = app.state.limiter
    # fastapi >= 0.139 会把 include_router 条目嵌套起来；需要遍历它们（与
    # 中间件的端点解析同样的坑——见 iter_flattened_routes）。
    for route in iter_flattened_routes(app.routes):
        path = getattr(route, "path", None)
        if path not in exempt_paths:
            continue
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None:
            continue
        name = f"{endpoint.__module__}.{endpoint.__name__}"
        limiter._exempt_routes.add(name)


def _build_adapter_factories() -> dict[object, object]:
    """返回 :class:`IntegrationKind` → 适配器工厂的映射（M1d-12..15）。

    每个值都是接受关键字参数
    ``integration`` / ``mcp_client`` / ``crypto`` / ``http_client`` 并返回
    已构造 :class:`IssueTrackerAdapter` 的可调用对象。调用点（例如
    :meth:`IntegrationService.sync_external`）每次请求构造一次适配器——
    使按行区分的状态（解密后的凭证、App installation id、令牌缓存）
    限定在该请求的生命周期内。

    返回注解写成 ``dict[object, object]`` 而不是
    ``dict[IntegrationKind, AdapterFactory]``，是为了让本辅助函数能在
    所有适配器落地之前先交付，而不强迫每个调用点认识
    构造签名的并集。
    """
    import httpx as _httpx
    from divine_db.models.integration import Integration as _IntegrationModel
    from divine_shared.domain.enums import IntegrationKind

    from divine_api.integrations.github_adapter import GitHubAdapter
    from divine_api.integrations.jira_adapter import JiraAdapter
    from divine_api.integrations.linear_adapter import LinearAdapter

    def _linear_factory(
        *, integration: _IntegrationModel, http_client: _httpx.AsyncClient
    ) -> LinearAdapter:
        """为单条 :class:`Integration` 构造 :class:`LinearAdapter`。"""
        return LinearAdapter(integration=integration, http_client=http_client)

    return {
        IntegrationKind.JIRA: JiraAdapter,
        IntegrationKind.LINEAR: _linear_factory,
        IntegrationKind.GITHUB: GitHubAdapter,
    }


def _build_default_ws_redis() -> object | None:
    """按需从 ``DIVINE_REDIS_URL`` 构造 :class:`redis.asyncio.Redis`。

    当环境变量未设置，或指向内存后端（``memory://``）时返回 ``None``——
    这两种情况下 WS 网关保持惰性（客户端尝试连接时端点以 ``4401``
    "unavailable" 关闭），使选择不使用 Redis 的开发 / 测试运行
    不付连接代价。测试在进入 lifespan 之前把 ``fakeredis`` 客户端
    注入 ``app.state.ws_redis``。

    返回类型写成 ``object | None``，以便 :mod:`redis.asyncio` 的 import
    留在本地——main.py 会被每个 CLI 脚本在启动时 import（包括
    openapi 导出脚本），我们不希望把 redis 异步客户端
    拖进从不提供 WS 的模块。lifespan 在把它交给
    ``WsConnectionManager`` 时用 ``# type: ignore[arg-type]`` 做类型转换。
    """
    import os

    url = os.environ.get("DIVINE_REDIS_URL")
    if not url or url.startswith("memory://"):
        return None
    try:
        from redis.asyncio import Redis
    except ImportError:  # pragma: no cover——redis 经 slowapi/arq 已是硬依赖
        return None
    client: object = Redis.from_url(url, decode_responses=False)
    return client


# 刻意**不**提供模块级 ``app = create_app()``。
# import 本模块必须无副作用：模块级实例会
# (a) 在每次 import 时触发 OTel BatchSpanProcessor / Prometheus 收集器注册
# （``scripts/export-openapi.py`` 之类的工具会让进程
# 重复埋点），(b) 在开发 / 测试运行中每次 import 泄漏一个后台线程。
# 生产 / 开发环境的 uvicorn 启动使用 ``--factory divine_api.main:create_app``
# （见 ``apps/api/src/divine_api/__main__.py`` 与 API Dockerfile 的 CMD）。
