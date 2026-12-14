"""写接口的角色门禁依赖（M1d-2+）。

租户成员依赖（``require_workspace_membership``）只证明调用方*属于*该工作区；按 ``docs/API.md``，写接口还要求 ``QA`` 及以上（``QA`` / ``ADMIN`` / ``OWNER``）。``VIEWER`` 可以自由读取，但不能改动。

用法::

@router.post(
    "/test-cases",
    dependencies=[Depends(require_role({Role.QA, Role.ADMIN, Role.OWNER}))],
)
async def create_test_case(...): ...

该工厂返回一个依赖闭包：取出已解析的 :class:`TenantContext`，当 ``ctx.role`` 不在允许集合内时抛 ``403``。保持无副作用，以便 ``Depends(...)`` 能在各路由间复用。
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, HTTPException, status
from divine_shared.domain.enums import Role

from divine_api.deps.scope import TenantContext, require_workspace_membership


def require_role(
    allowed: set[Role] | frozenset[Role], message: str | None = None
) -> Callable[[TenantContext], TenantContext]:
    """返回一个执行 ``ctx.role in allowed`` 的 FastAPI 依赖。

    成员角色不被允许时抛 ``403 Forbidden``。原样返回 :class:`TenantContext`，使处理函数仍能通过依赖链拿到带类型的 ``ctx``。
    """
    frozen_allowed = frozenset(allowed)

    def _checker(
        ctx: TenantContext = Depends(require_workspace_membership),
    ) -> TenantContext:
        if ctx.role not in frozen_allowed:
            detail = message or f"role '{ctx.role.value}' is not permitted on this endpoint"
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=detail,
            )
        return ctx

    return _checker
