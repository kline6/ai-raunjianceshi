"""Workspace 仓储。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from divine_db.models.tenancy import Membership
from divine_db.models.workspace import Workspace
from divine_db.repositories.base import AsyncRepository

if TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence


class WorkspaceCreate(BaseModel):
    slug: str
    name: str
    region: str = "ap-southeast-1"


class WorkspaceUpdate(BaseModel):
    name: str | None = None
    region: str | None = None
    mcp_routing_overrides: dict[str, Any] | None = None


class WorkspaceRepo(AsyncRepository[Workspace, WorkspaceCreate, WorkspaceUpdate]):
    model = Workspace

    async def list_for_user(self, user_id: uuid.UUID) -> Sequence[Workspace]:
        # 只有活跃（非墓碑）工作区 —— DELETE /workspaces/:id 会设置
        # ``deleted_at``，我们立刻从列表/详情里隐藏该行，于是
        # FE Danger Zone 确认后看不到僵尸条目，同时异步
        # ``workspace_cleanup`` ARQ 任务在拆除子项。
        stmt = (
            select(Workspace)
            .join(Membership, Membership.workspace_id == Workspace.id)
            .where(Membership.user_id == user_id, Workspace.deleted_at.is_(None))
            .order_by(Workspace.created_at.desc(), Workspace.id.desc())
        )
        return (await self.session.scalars(stmt)).all()

    async def mark_deleted(self, workspace_id: str) -> Workspace | None:
        """设置 ``deleted_at = now()`` 并返回该行（缺失时为 ``None``）。

        真正的子项清理由 ``workspace_cleanup`` ARQ 任务
        异步执行（见 ``apps/runner/.../workspace_cleanup.py``）。
        这里的墓碑只翻转可见性 —— 调用方负责
        入队该任务并提交周围的事务。

        """
        row = await self.get_by_id(workspace_id)
        if row is None:
            return None
        row.deleted_at = datetime.now(tz=UTC)
        await self.session.flush()
        return row

    async def get_by_slug(self, slug: str) -> Workspace | None:
        result: Workspace | None = await self.session.scalar(
            select(Workspace).where(Workspace.slug == slug)
        )
        return result

    async def list_memberships_for_user(self, user_id: uuid.UUID) -> Sequence[Membership]:
        """某用户的成员关系，父 ``workspace`` 已预加载。

        支撑 ``GET /auth/me`` —— 一次查询，不产生 N+1 去逐个取工作区。

        """
        stmt = (
            select(Membership)
            .where(Membership.user_id == user_id)
            .options(selectinload(Membership.workspace))
            .order_by(Membership.created_at.asc(), Membership.id.asc())
        )
        return (await self.session.scalars(stmt)).all()

    async def list_members(self, workspace_id: str) -> Sequence[Membership]:
        """某工作区的成员关系，``user`` 已预加载。

        支撑 ``GET /workspaces/:id/members`` —— 一次查询，无 N+1。

        """
        stmt = (
            select(Membership)
            .where(Membership.workspace_id == workspace_id)
            .options(selectinload(Membership.user))
            .order_by(Membership.created_at.asc(), Membership.id.asc())
        )
        return (await self.session.scalars(stmt)).all()
