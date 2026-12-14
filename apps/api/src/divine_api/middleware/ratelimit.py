"""基于 :mod:`slowapi` 的按受众限流（Task 12，docs/API.md §5）。

``_audience_key`` 函数把三类受众分到不同的桶：

1. **Bearer 令牌**（``Authorization: Bearer <token>``）——桶键
   ``token:<sha256(token)[:16]>``。更高的每分钟预算（1000/分钟）专用于
   CI/SDK 集成；通过在面向 SDK 的端点上按路由写 ``@limiter.limit(...)``
   覆盖来生效。M1a 没有仅限 SDK 的路由，因此这里只做文档说明，并在
   ``/capabilities`` 上作为接线示例演示。完整的受众分层限额随
   M4 的 SDK 一起落地。
2. **Cookie 会话**（``divine_session=...``）——桶键
   ``user:<sha256(cookie)[:16]>``。每个已认证浏览器共享稳定的
   会话 id，因此哈希后的 cookie 值就是一个稳定、匿名的桶 id。
   受全局 ``default_limits``（600/分钟）约束。
3. **匿名**（未认证）——桶键 ``ip:<client.host>``。同样 600/分钟
   预算；对 ``/health`` / ``/capabilities`` 的未认证探测适用此桶。

按路由覆盖（规划中，见 docs/API.md §5）：

- Webhook 路由（M1d 未来）——用 ``@limiter.exempt`` 豁免。
- Agent 路由（M3 未来）——``@limiter.limit("60/minute")``，按工作区计键。
- 生成路由（M3 未来）——``@limiter.limit("20/minute")``，按
  工作区计键。

匿名路由豁免（Issue I1）：

健康 / 探针 / 文档端点与公共流量共用匿名 IP 桶。为避免 Prometheus
抓取器与 k8s 存活探针消耗掉合法匿名用户的预算，以下路由
**始终豁免**限流器：

- ``/health``——存活探针（处理器带 ``@limiter.exempt`` 装饰器）。
- ``/capabilities/health``——公开健康探针（同上）。
- ``/openapi.json``——schema 文档（约 75KB）；在 :func:`divine_api.main._exempt_anonymous_routes`
  中，通过把 FastAPI 自动注册的处理器名插入
  ``Limiter._exempt_routes``（接线后）来豁免。
- ``/docs``——Swagger UI 外壳；机制同 ``/openapi.json``。
- ``/metrics``——Prometheus 暴露端点；机制相同（Prometheus 的
  ``instrumentator.expose`` 注册的处理器我们无法加装饰器）。

存储后端：设置了 ``DIVINE_REDIS_URL`` 时用 Redis（与 M0 的 docker-compose
一致），否则回落到进程内 ``memory://``，使没有 Redis 的开发 / 测试
仍可运行。``headers_enabled=True``，使标准的 ``Retry-After`` /
``X-RateLimit-*`` 头随每个响应返回。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from slowapi import Limiter
from starlette.middleware.base import BaseHTTPMiddleware

if TYPE_CHECKING:
    from collections.abc import Iterator

    from starlette.requests import Request
    from starlette.responses import Response

# slowapi 把 `default_limits` 标注为 ``list[str | Callable[..., str]]``（不变量
# 列表，见 PEP 484），因此这里的别名在不引入 `list[Any]` 的前提下让调用方保持诚实。
_LimitSpec = str | Callable[..., str]


def _hash_bucket(value: str) -> str:
    """返回 ``sha256(value)`` 的前 16 个十六进制字符——稳定的匿名桶 id。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _audience_key(request: Request) -> str:
    """解析入站请求所属的限流桶。

    顺序很重要：Bearer 优先于 cookie，cookie 优先于 IP。Bearer 前缀
    独立出来，使日后按路由的覆盖能只针对 SDK 受众
    （参见 M4 中 ``@limiter.limit("1000/minute", key_func=...)`` 的写法）。
    """
    auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
    if auth_header:
        prefix, _, token = auth_header.partition(" ")
        if prefix.lower() == "bearer" and token:
            return f"token:{_hash_bucket(token)}"

    session_cookie = request.cookies.get("divine_session")
    if session_cookie:
        return f"user:{_hash_bucket(session_cookie)}"

    client = request.client
    host = client.host if client is not None else "unknown"
    return f"ip:{host}"


def build_limiter(
    *,
    storage_uri: str | None = None,
    default_limits: list[_LimitSpec] | None = None,
    enabled: bool = True,
) -> Limiter:
    """构造绑定 ``_audience_key`` 的 :class:`slowapi.Limiter`。

    ``storage_uri`` 默认为 ``$DIVINE_REDIS_URL``（与 docker-compose 一致），
    并回落到 ``memory://``，使没有 Redis 的单元测试与开发 shell 仍可
    运行。``default_limits`` 作用于每个没有按路由覆盖的端点——
    正是它执行 600/分钟的 Web 用户预算。测试注入较低的限额
    （例如 ``["5/minute"]``），使超阈值的用例开销很低。
    """
    resolved_storage = storage_uri or os.environ.get("DIVINE_REDIS_URL", "memory://")
    resolved_defaults: list[_LimitSpec] = (
        default_limits if default_limits is not None else ["600/minute"]
    )
    return Limiter(
        key_func=_audience_key,
        storage_uri=resolved_storage,
        default_limits=resolved_defaults,
        headers_enabled=True,
        enabled=enabled,
    )


def iter_flattened_routes(routes: object) -> Iterator[object]:
    """逐个产出路由，并深入 fastapi >= 0.139 的 ``_IncludedRouter``。

    ``app.routes`` 不再展平 ``include_router`` 的结果；真正的
    APIRoute 挂在每个条目的 ``original_router`` 上。过去靠扫描
    ``app.routes`` 找端点的调用方必须改走这里。
    """
    for route in routes:  # type: ignore[attr-defined]
        yield route
        sub = getattr(route, "routes", None) or getattr(
            getattr(route, "original_router", None), "routes", None
        )
        if sub:
            yield from iter_flattened_routes(sub)


def _resolve_endpoint(routes: object, scope: dict[str, object]) -> Callable[..., object] | None:
    """递归解析 ``scope`` 对应的端点函数。

    fastapi >= 0.139 把每个 ``include_router`` 注册为 ``app.routes`` 中的嵌套
    ``_IncludedRouter`` 条目，而不是展平 APIRoute。于是 slowapi 那个扁平的
    ``_find_route_handler`` 会把每个被 include 的路由解析成 ``None``，而它的
    中间件把 ``None`` 当作豁免——静默地让整个 /api/v1 表面上
    的限流失效。本遍历器会深入任何暴露 ``.routes`` 的对象。
    """
    from starlette.routing import Match

    for route in routes:  # type: ignore[attr-defined]
        endpoint = getattr(route, "endpoint", None)
        matcher = getattr(route, "matches", None)
        child_scope: dict[str, object] = {}
        if matcher is not None:
            match, child_scope = matcher(scope)
            if match == Match.NONE:
                continue
            if match == Match.FULL and endpoint is not None:
                return endpoint  # type: ignore[no-any-return]
        # fastapi 的 _IncludedRouter 不暴露 ``.routes``；真正的 APIRoute
        # 挂在 ``original_router`` 上（它们的路径已带前缀）。
        sub_routes = getattr(route, "routes", None) or getattr(
            getattr(route, "original_router", None), "routes", None
        )
        if sub_routes:
            found = _resolve_endpoint(sub_routes, {**scope, **child_scope})
            if found is not None:
                return found
    return None


class RouterAwareSlowAPIMiddleware(BaseHTTPMiddleware):
    """带嵌套路由器端点解析的 slowapi 中间件。

    契约与 :class:`slowapi.middleware.SlowAPIMiddleware` 相同，但
    处理器查找改用 :func:`_resolve_endpoint`（其 docstring 解释了它
    修补的 fastapi 0.139 ``_IncludedRouter`` 缺口）。
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        from slowapi.middleware import _should_exempt, sync_check_limits

        app = request.app
        limiter: Limiter = app.state.limiter
        if not limiter.enabled:
            return await call_next(request)

        handler = _resolve_endpoint(app.routes, dict(request.scope))
        if _should_exempt(limiter, handler):
            return await call_next(request)

        error_response, should_inject_headers = sync_check_limits(limiter, request, handler, app)
        if error_response is not None:
            return error_response

        response = await call_next(request)
        if should_inject_headers:
            response = limiter._inject_headers(response, request.state.view_rate_limit)
        return response
