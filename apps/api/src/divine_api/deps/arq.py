"""FastAPI 依赖：共享的 :class:`arq.connections.ArqRedis` 连接池。

连接池在首次调用时按应用构建一次，并挂在 ``app.state.arq`` 上供后续请求复用（ARQ 的 ``ArqRedis`` 是带连接池的 :class:`redis.asyncio.Redis` 子类——每个请求新建客户端会在热路径上多烧一次 TCP 连接）。

redis URL 取自 ``DIVINE_REDIS_URL``（与 WS 网关、限流器同一环境变量）。测试通过 ``app.dependency_overrides[get_arq]`` 注入基于 fakeredis 的 :class:`ArqRedis`，使创建执行的测试不会真的连上 broker。
"""

from __future__ import annotations

import os

from arq.connections import ArqRedis, RedisSettings, create_pool
from fastapi import Request


async def get_arq(request: Request) -> ArqRedis | None:
    """返回挂在 ``app.state.arq`` 上的共享 :class:`ArqRedis`，首次命中时构建。"""
    from fastapi import HTTPException, status

    from divine_api.settings import get_settings

    if get_settings().mode == "local":
        return None
    existing = getattr(request.app.state, "arq", None)
    if isinstance(existing, ArqRedis):
        return existing
    url = os.environ.get("DIVINE_REDIS_URL", "redis://localhost:6379/0")
    try:
        pool = await create_pool(RedisSettings.from_dsn(url))
        request.app.state.arq = pool
        return pool
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Redis queue unavailable in server mode: {exc}",
        ) from exc
