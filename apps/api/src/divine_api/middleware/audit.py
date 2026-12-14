"""请求作用域的审计归属中间件。

把 :class:`~divine_db.audit.AuditContext` 绑定到每请求的
:data:`~divine_db.audit.audit_ctx` ``ContextVar`` 上，使全局 SQLAlchemy
``after_flush`` 监听器能把每次变更归属于工作区 + 调用方 +
来源。

M1a 的限制——此处 ``user_id`` 留为 ``None``：
  认证由**路由依赖**（``current_active_user``）解析，而它在 ASGI 栈中
  晚于本中间件执行。因此中间件看不到已认证用户。我们填充路由前
  可得的信息（``ip_address``、``user_agent``，以及来自 ``X-Workspace-Id``
  请求头的 ``workspace_id``）。具体的 ``user_id`` 归属在 M1d 落地——届时
  变更类服务方法会从解析出的 ``TenantContext`` 中设置它。M1a 可以接受，
  因为目前还没有变更类端点。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.requests import Request
from divine_db.audit import AuditContext, audit_ctx

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send


class AuditContextMiddleware:
    """在请求生命周期内用入站请求设置 :data:`audit_ctx`。

    纯 ASGI 中间件（不承担 ``BaseHTTPMiddleware`` 的开销）。上下文令牌
    总在 ``finally`` 中重置，使失败 / 中止的请求绝不把归属信息
    泄漏给池中的 worker。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive=receive)
        ctx = AuditContext(
            user_id=None,  # M1a：见模块 docstring——后续在服务层设置
            workspace_id=request.headers.get("X-Workspace-Id"),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
        token = audit_ctx.set(ctx)
        try:
            await self.app(scope, receive, send)
        finally:
            audit_ctx.reset(token)
