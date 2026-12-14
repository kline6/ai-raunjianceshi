"""Span 属性富化中间件。

读取每请求的 :class:`~divine_db.audit.AuditContext`（由
:class:`~divine_api.middleware.audit.AuditContextMiddleware` 填充），并给
当前激活的 OTel span 打上多租户归属标签
（``workspace.id`` / ``user.id``）以及启动期的 ``llm.status``。

ASGI 顺序：
  必须挂在 :class:`AuditContextMiddleware` **之后**，这样我们运行时
  ``audit_ctx.get()`` 已填充。FastAPI 的后加中间件在最外层（最近添加的
  包裹先前添加的），因此在审计中间件之后调用 ``app.add_middleware(...)``
  会把本层放在它**内部**——正是我们想要的效果
  （审计先设好 ContextVar，我们再读取）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from opentelemetry import trace
from divine_db.audit import audit_ctx

if TYPE_CHECKING:
    from fastapi import FastAPI
    from starlette.types import ASGIApp, Receive, Scope, Send


class SpanAttributesMiddleware:
    """从请求上下文给激活的 OTel span 打上 workspace/user/就绪状态标签。"""

    def __init__(self, app: ASGIApp, fastapi_app: FastAPI) -> None:
        self.app = app
        self._fastapi_app = fastapi_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        span = trace.get_current_span()
        ctx = audit_ctx.get()
        attrs: dict[str, str] = {}
        if ctx is not None:
            if ctx.workspace_id:
                attrs["workspace.id"] = ctx.workspace_id
            if ctx.user_id:
                attrs["user.id"] = ctx.user_id
        capabilities = getattr(self._fastapi_app.state, "capabilities", None)
        llm_status = getattr(
            getattr(getattr(capabilities, "llm", None), "status", None), "value", None
        )
        if isinstance(llm_status, str) and llm_status:
            attrs["llm.status"] = llm_status
        if attrs and span.is_recording():
            span.set_attributes(attrs)

        await self.app(scope, receive, send)
