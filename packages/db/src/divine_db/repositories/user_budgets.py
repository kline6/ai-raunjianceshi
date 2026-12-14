"""UserBudget 仓储（M7-1）。"""

from __future__ import annotations

import uuid
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import select
from divine_db.models.user_budget import UserBudget
from divine_db.repositories.base import AsyncRepository


class UserBudgetCreate(BaseModel):
    workspace_id: str
    user_id: uuid.UUID
    daily_cap_usd: Decimal = Decimal("0")
    monthly_cap_usd: Decimal = Decimal("0")


class UserBudgetUpdate(BaseModel):
    daily_cap_usd: Decimal | None = None
    monthly_cap_usd: Decimal | None = None


class UserBudgetRepo(AsyncRepository[UserBudget, UserBudgetCreate, UserBudgetUpdate]):
    model = UserBudget

    async def get_by_workspace_user(
        self, workspace_id: str, user_id: uuid.UUID
    ) -> UserBudget | None:
        """返回 ``(workspace_id, user_id)`` 的预算行，或 ``None``。"""
        result: UserBudget | None = await self.session.scalar(
            select(UserBudget).where(
                UserBudget.workspace_id == workspace_id,
                UserBudget.user_id == user_id,
            )
        )
        return result

    async def list_for_workspace(self, workspace_id: str) -> list[UserBudget]:
        """返回某工作区的全部预算行，按创建时间排序。"""
        rows = list(
            (
                await self.session.scalars(
                    select(UserBudget)
                    .where(UserBudget.workspace_id == workspace_id)
                    .order_by(UserBudget.created_at.asc())
                )
            ).all()
        )
        return rows

    async def upsert(
        self,
        workspace_id: str,
        user_id: uuid.UUID,
        daily_cap_usd: Decimal,
        monthly_cap_usd: Decimal,
    ) -> UserBudget:
        """创建或更新 ``(workspace_id, user_id)`` 的预算行。"""
        row = await self.get_by_workspace_user(workspace_id, user_id)
        if row is None:
            row = UserBudget(
                workspace_id=workspace_id,
                user_id=user_id,
                daily_cap_usd=daily_cap_usd,
                monthly_cap_usd=monthly_cap_usd,
            )
            self.session.add(row)
        else:
            row.daily_cap_usd = daily_cap_usd
            row.monthly_cap_usd = monthly_cap_usd
        await self.session.flush()
        return row

    async def delete_by_workspace_user(self, workspace_id: str, user_id: uuid.UUID) -> bool:
        """删除预算行；存在则返回 True。"""
        row = await self.get_by_workspace_user(workspace_id, user_id)
        if row is None:
            return False
        await self.session.delete(row)
        await self.session.flush()
        return True
