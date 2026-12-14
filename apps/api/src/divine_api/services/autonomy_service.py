"""自主度服务（M3-15 / M3-16，docs/AUTONOMY.md §6）。

负责按工作区的自主度旋钮：等级（``manual`` / ``assist`` /
``semi_auto`` / ``auto``）加上按功能的覆盖项。等级持久化在
``WorkspaceCapability.autonomy_level`` 上；覆盖项位于
``features_json['autonomy_overrides']``（与 M2-9 的
``routing_overrides`` 并存）。每次写入都记审计日志，并重新计算
门禁层所消费的有效开关映射。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from divine_core.autonomy import (
    AutonomyConfig,
    UnknownOverrideKeyError,
    compute_effective,
    validate_overrides,
)
from divine_core.capabilities import AutonomyLevel as CoreAutonomy
from divine_core.capabilities import LlmStatus
from divine_db.audit import write_audit
from divine_db.repositories.workspace_capabilities import WorkspaceCapabilityRepo
from divine_shared.domain.enums import AutonomyLevel

from divine_api.deps.tier import workspace_llm_status

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from divine_api.deps.scope import TenantContext

_OVERRIDES_KEY = "autonomy_overrides"
_UPDATED_BY_KEY = "autonomy_updated_by"


class AutonomyError(Exception):
    """自主度写入校验失败。``code`` 是 API 错误码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AutonomyView:
    """返回给路由的已解析自主度状态（映射为 API 形状）。"""

    def __init__(
        self,
        *,
        level: AutonomyLevel,
        overrides: dict[str, bool],
        effective: dict[str, bool],
        llm_status: LlmStatus,
        updated_at: datetime | None,
        updated_by: str | None,
    ) -> None:
        self.level = level
        self.overrides = overrides
        self.effective = effective
        self.llm_status = llm_status
        self.updated_at = updated_at
        self.updated_by = updated_by


class AutonomyService:
    def __init__(self, session: AsyncSession, ctx: TenantContext) -> None:
        self._session = session
        self._ctx = ctx
        self._caps = WorkspaceCapabilityRepo(session)

    async def get(self) -> AutonomyView:
        """返回当前等级 + 覆盖项 + 计算出的有效映射。"""
        row = await self._caps.get(self._ctx.workspace_id)
        if row is None:
            level = AutonomyLevel.MANUAL
            overrides: dict[str, bool] = {}
            updated_at = None
            updated_by = None
        else:
            level = row.autonomy_level
            raw = row.features_json.get(_OVERRIDES_KEY, {})
            overrides = {k: bool(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
            updated_at = row.updated_at
            updated_by_raw = row.features_json.get(_UPDATED_BY_KEY)
            updated_by = updated_by_raw if isinstance(updated_by_raw, str) else None
        effective = compute_effective(
            AutonomyConfig(level=CoreAutonomy(level.value), overrides=overrides)
        )
        llm_state = await workspace_llm_status(self._session, self._ctx.workspace_id)
        return AutonomyView(
            level=level,
            overrides=overrides,
            effective=effective,
            llm_status=llm_state,
            updated_at=updated_at,
            updated_by=updated_by,
        )

    async def set(
        self, *, level: AutonomyLevel, overrides: dict[str, bool], reason: str | None
    ) -> AutonomyView:
        """持久化新的自主度配置（已校验 + 已审计）。仅 ADMIN+。"""
        llm_state = await workspace_llm_status(self._session, self._ctx.workspace_id)
        if llm_state is not LlmStatus.READY and level is not AutonomyLevel.MANUAL:
            raise AutonomyError(
                "AUTONOMY_REQUIRES_LLM",
                "manual autonomy is required until the workspace LLM is validated",
            )
        try:
            validate_overrides(overrides)
        except UnknownOverrideKeyError as exc:
            raise AutonomyError("UNKNOWN_OVERRIDE_KEY", str(exc)) from exc

        before = await self.get()

        current = await self._caps.get(self._ctx.workspace_id)
        features: dict[str, object] = dict(current.features_json) if current else {}
        features[_OVERRIDES_KEY] = overrides
        if self._ctx.user_id:
            features[_UPDATED_BY_KEY] = self._ctx.user_id

        await self._caps.upsert(
            self._ctx.workspace_id,
            autonomy=level,
            features=features,
        )
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="autonomy.update",
            resource_type="workspace",
            resource_id=self._ctx.workspace_id,
            metadata={
                "actor_type": "user",
                "before": {"level": before.level.value, "overrides": before.overrides},
                "after": {"level": level.value, "overrides": overrides},
                "reason": reason,
            },
        )
        await self._session.commit()
        return await self.get()


__all__ = ["AutonomyError", "AutonomyService", "AutonomyView"]
