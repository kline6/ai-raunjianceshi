"""成本跟踪服务（M3-14 + M7，docs/CAPABILITY_TIERS.md §12）。

把 ``AgentSession.cost_usd`` + token 计数（由每次 LLM
生成器 / 诊断经 LiteLLM 的 ``completion_cost`` 写入）聚合为按工作区、
按服务商、按种类的汇总，外加预算强制。

M3：软性日预算守卫（仅提示——打 ``over_budget`` 标记）。
M7：经 ``check_user_hard_stop()`` 硬停、经 ``UserBudget`` 的按用户上限、
    经 ``get_cheaper_model()`` 的模型自动降级选择。
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from divine_db.models.agent import AgentSession
from divine_db.repositories.llm_configs import LLMConfigRepo
from divine_db.repositories.user_budgets import UserBudgetRepo

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_log = logging.getLogger(__name__)
_DEFAULT_DAILY_CAP_USD = 50.0

# ---------------------------------------------------------------------------
# 自动降级模型映射（M7-2）
# ---------------------------------------------------------------------------
_DOWNGRADE_MAP: dict[str, str] = {
    # Anthropic
    "claude-opus-4-5": "claude-sonnet-4-5",
    "claude-opus-4": "claude-sonnet-4",
    "claude-opus-3-5": "claude-sonnet-3-5",
    "claude-opus-3": "claude-sonnet-3",
    "claude-sonnet-4-5": "claude-haiku-3-5",
    "claude-sonnet-4": "claude-haiku-3",
    "claude-sonnet-3-5": "claude-haiku-3",
    "claude-sonnet-3": "claude-haiku-3",
    # OpenAI
    "gpt-4o": "gpt-3.5-turbo",
    "gpt-4-turbo": "gpt-3.5-turbo",
    "gpt-4": "gpt-3.5-turbo",
    "gpt-4-32k": "gpt-3.5-turbo",
    # Google
    "gemini-pro": "gemini-flash",
    "gemini-1.5-pro": "gemini-1.5-flash",
    "gemini-2.0-pro": "gemini-2.0-flash",
}


def get_cheaper_model(current_model: str, spend_usd: float, threshold_usd: float) -> str | None:
    """``spend_usd > threshold_usd`` 时返回更便宜的模型别名，否则 ``None``。

        降级映射覆盖常见的 Anthropic、OpenAI 与 Google 模型。若
        当前模型没有已知的更便宜替代，或花费尚未越过
        阈值，则返回 ``None``，调用方应原样使用
        原模型。

        参数：
            current_model：裸模型 id（例如 ``"claude-opus-4-5"``）。
            spend_usd：相关窗口（今天）的当前工作区花费。
            threshold_usd：LLMConfig 中的 ``auto_downgrade_threshold_usd``。
                传 ``0`` 或负值以始终视为「低于阈值」。

        返回：
            更便宜的模型字符串，无需 / 未知降级时为 ``None``。
    """
    if threshold_usd <= 0 or spend_usd <= threshold_usd:
        return None
    # 归一化：若存在服务商前缀则剥掉（例如 "anthropic/claude-opus-4-5"）
    bare = current_model.split("/")[-1].lower()
    cheaper = _DOWNGRADE_MAP.get(bare)
    if cheaper:
        _log.warning(
            "auto_downgrade: spend=$%.4f > threshold=$%.4f, switching %s → %s",
            spend_usd,
            threshold_usd,
            current_model,
            cheaper,
        )
    return cheaper


# ---------------------------------------------------------------------------
# 领域对象
# ---------------------------------------------------------------------------


class ProviderCost:
    def __init__(
        self, provider: str, cost_usd: float, tokens_in: int, tokens_out: int, sessions: int
    ) -> None:
        self.provider = provider
        self.cost_usd = cost_usd
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out
        self.sessions = sessions


class KindCost:
    def __init__(self, kind: str, cost_usd: float, sessions: int) -> None:
        self.kind = kind
        self.cost_usd = cost_usd
        self.sessions = sessions


class Budget:
    def __init__(self, daily_cap_usd: float, today_spend_usd: float) -> None:
        self.daily_cap_usd = daily_cap_usd
        self.today_spend_usd = today_spend_usd
        self.over_budget = today_spend_usd >= daily_cap_usd
        self.alert: str | None = (
            f"Daily LLM spend ${today_spend_usd:.2f} has reached the ${daily_cap_usd:.2f} cap."
            if self.over_budget
            else None
        )


class UserSpend:
    """供 M7 用户预算端点使用的按用户花费汇总。"""

    def __init__(
        self,
        user_id: uuid.UUID,
        daily_cap_usd: float,
        monthly_cap_usd: float,
        today_spend_usd: float,
        month_spend_usd: float,
    ) -> None:
        self.user_id = user_id
        self.daily_cap_usd = daily_cap_usd
        self.monthly_cap_usd = monthly_cap_usd
        self.today_spend_usd = today_spend_usd
        self.month_spend_usd = month_spend_usd
        self.daily_over = daily_cap_usd > 0 and today_spend_usd >= daily_cap_usd
        self.monthly_over = monthly_cap_usd > 0 and month_spend_usd >= monthly_cap_usd


class CostSummary:
    def __init__(
        self,
        *,
        total_cost_usd: float,
        total_tokens_in: int,
        total_tokens_out: int,
        session_count: int,
        window_days: int,
        by_provider: list[ProviderCost],
        by_kind: list[KindCost],
        budget: Budget,
    ) -> None:
        self.total_cost_usd = total_cost_usd
        self.total_tokens_in = total_tokens_in
        self.total_tokens_out = total_tokens_out
        self.session_count = session_count
        self.window_days = window_days
        self.by_provider = by_provider
        self.by_kind = by_kind
        self.budget = budget


def _f(value: object) -> float:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    return 0.0


# ---------------------------------------------------------------------------
# 服务
# ---------------------------------------------------------------------------


class CostService:
    def __init__(self, session: AsyncSession, workspace_id: str) -> None:
        self._session = session
        self._workspace_id = workspace_id

    async def summary(self, *, window_days: int = 30, now: datetime | None = None) -> CostSummary:
        """聚合最近 ``window_days`` 的花费 + 今日预算。"""
        current = now or datetime.now(tz=UTC)
        window_start = current - timedelta(days=window_days)
        ws = self._workspace_id

        totals_stmt = select(
            func.coalesce(func.sum(AgentSession.cost_usd), 0),
            func.coalesce(func.sum(AgentSession.tokens_in), 0),
            func.coalesce(func.sum(AgentSession.tokens_out), 0),
            func.count(AgentSession.id),
        ).where(AgentSession.workspace_id == ws, AgentSession.started_at >= window_start)
        total_cost, tokens_in, tokens_out, count = (await self._session.execute(totals_stmt)).one()

        provider_stmt = (
            select(
                AgentSession.provider,
                func.coalesce(func.sum(AgentSession.cost_usd), 0),
                func.coalesce(func.sum(AgentSession.tokens_in), 0),
                func.coalesce(func.sum(AgentSession.tokens_out), 0),
                func.count(AgentSession.id),
            )
            .where(AgentSession.workspace_id == ws, AgentSession.started_at >= window_start)
            .group_by(AgentSession.provider)
            .order_by(func.coalesce(func.sum(AgentSession.cost_usd), 0).desc())
        )
        by_provider = [
            ProviderCost(p, _f(c), int(ti), int(to), int(s))
            for p, c, ti, to, s in (await self._session.execute(provider_stmt)).all()
        ]

        kind_stmt = (
            select(
                AgentSession.kind,
                func.coalesce(func.sum(AgentSession.cost_usd), 0),
                func.count(AgentSession.id),
            )
            .where(AgentSession.workspace_id == ws, AgentSession.started_at >= window_start)
            .group_by(AgentSession.kind)
        )
        by_kind = [
            KindCost(k.value if hasattr(k, "value") else str(k), _f(c), int(s))
            for k, c, s in (await self._session.execute(kind_stmt)).all()
        ]

        day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
        today_stmt = select(func.coalesce(func.sum(AgentSession.cost_usd), 0)).where(
            AgentSession.workspace_id == ws, AgentSession.started_at >= day_start
        )
        today_spend = _f((await self._session.execute(today_stmt)).scalar_one())

        budget = Budget(daily_cap_usd=await self._daily_cap(), today_spend_usd=today_spend)
        return CostSummary(
            total_cost_usd=_f(total_cost),
            total_tokens_in=int(tokens_in),
            total_tokens_out=int(tokens_out),
            session_count=int(count),
            window_days=window_days,
            by_provider=by_provider,
            by_kind=by_kind,
            budget=budget,
        )

    async def per_user_summary(
        self,
        user_id: uuid.UUID,
        *,
        now: datetime | None = None,
    ) -> UserSpend:
        """返回该工作区中单个用户今日 / 本月花费 + 上限。

                上限从 ``user_budgets`` 读取；花费从
                ``agent_sessions`` 聚合，过滤条件为 ``(workspace_id, user_id)``。
        """
        current = now or datetime.now(tz=UTC)
        day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
        month_start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        ws = self._workspace_id

        today_stmt = select(func.coalesce(func.sum(AgentSession.cost_usd), 0)).where(
            AgentSession.workspace_id == ws,
            AgentSession.user_id == user_id,
            AgentSession.started_at >= day_start,
        )
        today_spend = _f((await self._session.execute(today_stmt)).scalar_one())

        month_stmt = select(func.coalesce(func.sum(AgentSession.cost_usd), 0)).where(
            AgentSession.workspace_id == ws,
            AgentSession.user_id == user_id,
            AgentSession.started_at >= month_start,
        )
        month_spend = _f((await self._session.execute(month_stmt)).scalar_one())

        budget_row = await UserBudgetRepo(self._session).get_by_workspace_user(ws, user_id)
        daily_cap = _f(budget_row.daily_cap_usd) if budget_row else 0.0
        monthly_cap = _f(budget_row.monthly_cap_usd) if budget_row else 0.0

        return UserSpend(
            user_id=user_id,
            daily_cap_usd=daily_cap,
            monthly_cap_usd=monthly_cap,
            today_spend_usd=today_spend,
            month_spend_usd=month_spend,
        )

    async def check_user_hard_stop(
        self,
        user_id: uuid.UUID,
        *,
        now: datetime | None = None,
    ) -> tuple[bool, str, float, float]:
        """检查用户是否已超出其日或月上限。

                返回：
                    ``(exceeded, limit_type, cap_usd, current_usd)``，其中 ``exceeded``
                    在应施加硬停时为 ``True``。``limit_type`` 为
                    ``"daily"`` 或 ``"monthly"``；``cap_usd`` 是已配置的上限；
                    ``current_usd`` 是该窗口内累计的花费。

                    未配置上限（cap == 0）或花费在限额内时，
                    ``exceeded`` 为 ``False``，其余值为零 / 空串。
        """
        spend = await self.per_user_summary(user_id, now=now)

        if spend.daily_cap_usd > 0 and spend.today_spend_usd >= spend.daily_cap_usd:
            return True, "daily", spend.daily_cap_usd, spend.today_spend_usd

        if spend.monthly_cap_usd > 0 and spend.month_spend_usd >= spend.monthly_cap_usd:
            return True, "monthly", spend.monthly_cap_usd, spend.month_spend_usd

        return False, "", 0.0, 0.0

    async def workspace_today_spend(self, *, now: datetime | None = None) -> float:
        """返回工作区今日总花费（供 LiteLLM 自动降级检查使用）。"""
        current = now or datetime.now(tz=UTC)
        day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
        stmt = select(func.coalesce(func.sum(AgentSession.cost_usd), 0)).where(
            AgentSession.workspace_id == self._workspace_id,
            AgentSession.started_at >= day_start,
        )
        return _f((await self._session.execute(stmt)).scalar_one())

    async def auto_downgrade_threshold(self) -> float | None:
        """从活跃 LLMConfig 读取 ``auto_downgrade_threshold_usd``。

                工作区无活跃配置或该字段未设置时返回 ``None``
                ——表示自动降级已禁用。
        """
        config = await LLMConfigRepo(self._session).get_active(self._workspace_id)
        if config is None:
            return None
        raw = config.config_json.get("auto_downgrade_threshold_usd")
        if isinstance(raw, (int, float)) and raw > 0:
            return float(raw)
        return None

    async def _daily_cap(self) -> float:
        """从活跃 LLMConfig 解析日上限（默认 $50）。"""
        config = await LLMConfigRepo(self._session).get_active(self._workspace_id)
        if config is None:
            return _DEFAULT_DAILY_CAP_USD
        raw = config.config_json.get("daily_cap_usd")
        if isinstance(raw, (int, float)) and raw > 0:
            return float(raw)
        return _DEFAULT_DAILY_CAP_USD
