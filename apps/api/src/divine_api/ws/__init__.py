"""WebSocket 网关——经 JWT 认证的 `/ws` 端点 + Redis pub/sub 桥。

网关通过 ``?token=`` 查询参数接收 FastAPI-Users JWT（cookie 在跨源 WS 升级中
无法可靠存活），用与 HTTP cookie 认证相同的 ``JWTStrategy`` 校验，
然后为每个连接维护一个已订阅 Redis 频道的集合。单个后台任务
经 ``redis.asyncio.client.PubSub`` 读取所有已订阅频道，把收到的载荷
扇出给订阅了该频道的每个连接。

系统其余部分目前产生的主题：
* ``run:<id>``——runner 步骤 / 日志 / 完成事件（Task 6、8、15）
* ``workspace:<id>``——工作区作用域事件（mcp.provider.health、capability.changed）
"""
