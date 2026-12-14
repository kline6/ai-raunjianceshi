"""FastAPI 依赖：webhook 去重 SETNX 所用的 Redis 客户端（M1d-16..18）。

各 webhook 接收端（GitLab push、GitHub push/PR、Jira issue_updated）都在短 TTL 窗口内用 Redis ``SETNX`` 对事件元组去重：
- GitHub/GitLab：``(project_id, commit_sha, trigger)``
- Jira：``(workspace_id, issue_key, changelog_id)``

这里复用已有的 ARQ 连接池（``app.state.arq``）——它本就是带连接池的 ``redis.asyncio.Redis`` 子类，仅为 SETNX 再开一个池只会多耗文件描述符，换不来我们需要的隔离。

测试用 ``fakeredis.aioredis.FakeRedis`` 覆盖该依赖，因此接收端测试集从不连真实 broker。该覆盖完全绕开 :mod:`arq`——满足 :mod:`divine_api.services.webhook_receiver_service` 里 ``set(nx=True, ex=…)`` 调用，``fakeredis`` 足够。
"""

from __future__ import annotations

from fastapi import Depends

from divine_api.deps.arq import get_arq


async def get_dedup_redis(arq: object = Depends(get_arq)) -> object:
    """为 webhook 去重 SETNX 调用返回兼容 Redis 的客户端。

    返回类型写作 ``object``（而非 ``Redis``），因为测试注入了 ``fakeredis``——两者都满足接收端服务上声明的结构化 ``set(name, value, *, nx, ex)`` Protocol。调用方在边界处再转型。
    """
    return arq
