"""Project 仓储（经每个方法的 ``workspace_id`` 按工作区作用域）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from pydantic import BaseModel
from sqlalchemy import func, or_, select, update
from divine_db.models.case import TestCase
from divine_db.models.project import Project, Suite
from divine_db.repositories.base import AsyncRepository

if TYPE_CHECKING:
    from collections.abc import Sequence


class ProjectCreate(BaseModel):
    workspace_id: str
    slug: str
    name: str
    description: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    gating_suite_id: str | None = None
    default_mcp_routing: dict[str, Any] | None = None


class ProjectRepo(AsyncRepository[Project, ProjectCreate, ProjectUpdate]):
    model = Project

    async def list_by_workspace(self, workspace_id: str) -> Sequence[Project]:
        """列出某工作区的活跃（未删除）项目。

        ``deleted_at IS NULL`` 谓词命中部分索引
        ``ix_projects_workspace_active``（M1d-5 迁移）。

        """
        stmt = (
            select(Project)
            .where(Project.workspace_id == workspace_id, Project.deleted_at.is_(None))
            .order_by(Project.created_at.desc(), Project.id.desc())
        )
        return (await self.session.scalars(stmt)).all()

    async def list_by_workspace_paginated(
        self,
        workspace_id: str,
        *,
        cursor: tuple[datetime, str] | None = None,
        limit: int = 20,
    ) -> tuple[Sequence[Project], tuple[datetime, str] | None]:
        """某工作区活跃项目的 keyset 页（最新在前，id 破平）。"""
        return await self.list_paginated(
            cursor=cursor,
            limit=limit,
            filters={"workspace_id": workspace_id, "deleted_at": None},
        )

    async def get_by_slug(self, workspace_id: str, slug: str) -> Project | None:
        """按给定 slug 返回任意项目（活跃或已墓碑）。

        slug 唯一性在 ``UniqueConstraint`` 层强制 —— 软删除的
        行在硬清理之前仍占用该 slug。

        """
        stmt = select(Project).where(Project.workspace_id == workspace_id, Project.slug == slug)
        result: Project | None = await self.session.scalar(stmt)
        return result

    async def get_active_by_id(self, project_id: str) -> Project | None:
        """返回未删除的项目，或 ``None``。

        需要对已墓碑行操作的调用方（例如 ``restore``）使用基类仓储的
        :meth:`get_by_id` 并自行检查 ``deleted_at``。

        """
        stmt = select(Project).where(Project.id == project_id, Project.deleted_at.is_(None))
        result: Project | None = await self.session.scalar(stmt)
        return result

    async def resolve_ref(self, workspace_id: str, ref: str) -> Project | None:
        """``workspace_id`` 中按 id、slug 或名称（不区分大小写）匹配的活跃项目。"""
        wanted = ref.strip().lower()
        stmt = (
            select(Project)
            .where(
                Project.workspace_id == workspace_id,
                Project.deleted_at.is_(None),
                or_(
                    Project.id == ref.strip(),
                    func.lower(Project.slug) == wanted,
                    func.lower(Project.name) == wanted,
                ),
            )
            .order_by(Project.created_at.asc())
            .limit(1)
        )
        result: Project | None = await self.session.scalar(stmt)
        return result

    async def active_counts(self, project_ids: Sequence[str]) -> dict[str, tuple[int, int]]:
        """把项目 id 映射到（其活跃测试集数、其中活跃用例数），一次分组查询。

        没有活跃测试集的项目不出现；调用方默认取 ``(0, 0)``。

        """
        if not project_ids:
            return {}
        stmt = (
            select(
                Suite.project_id,
                func.count(func.distinct(Suite.id)),
                func.count(TestCase.id),
            )
            .outerjoin(TestCase, (TestCase.suite_id == Suite.id) & TestCase.deleted_at.is_(None))
            .where(Suite.project_id.in_(project_ids), Suite.deleted_at.is_(None))
            .group_by(Suite.project_id)
        )
        return {
            pid: (int(suites), int(cases))
            for pid, suites, cases in (await self.session.execute(stmt)).all()
        }

    # ------------------------------------------------------------------
    # M1d-5 写入辅助方法
    # ------------------------------------------------------------------

    async def count_active_suites(self, project_id: str) -> int:
        """``project_id`` 中未删除测试集的数量（级联前置检查）。"""
        from sqlalchemy import func

        stmt = select(func.count(Suite.id)).where(
            Suite.project_id == project_id, Suite.deleted_at.is_(None)
        )
        result: int | None = await self.session.scalar(stmt)
        return result or 0

    async def count_active_cases(self, project_id: str) -> int:
        """``project_id`` 中未删除用例的数量（经其活跃测试集）。"""
        from sqlalchemy import func

        stmt = (
            select(func.count(TestCase.id))
            .join(Suite, Suite.id == TestCase.suite_id)
            .where(Suite.project_id == project_id, TestCase.deleted_at.is_(None))
        )
        result: int | None = await self.session.scalar(stmt)
        return result or 0

    async def soft_delete_with_cascade(
        self,
        project_id: str,
        *,
        deleted_at: datetime | None = None,
    ) -> tuple[bool, list[str], list[str]]:
        """把项目 + 其每个活跃子测试集 + 子用例标记为软删除。

        返回 ``(project_touched, cascaded_suite_ids, cascaded_case_ids)``，
        于是调用方可以构造审计载荷 + WS 事件。若项目
        已被墓碑，``project_touched`` 为 False —— 让操作在仓储层
        保持幂等。使用批量 ``UPDATE`` 语句，于是每次调用
        落三次写（项目 + 测试集 + 用例），而不是
        ``len(children) + 1`` 次。

        """
        stamp = deleted_at or datetime.now(tz=UTC)

        # 在批量更新之前先捕获级联集合，这样我们能在响应里审计 /
        # 发出它们。按 ``id`` 升序，使级联载荷在多次测试
        # 运行之间保持稳定。
        cascaded_suites = list(
            (
                await self.session.scalars(
                    select(Suite.id)
                    .where(Suite.project_id == project_id, Suite.deleted_at.is_(None))
                    .order_by(Suite.id.asc())
                )
            ).all()
        )
        cascaded_cases = list(
            (
                await self.session.scalars(
                    select(TestCase.id)
                    .join(Suite, Suite.id == TestCase.suite_id)
                    .where(Suite.project_id == project_id, TestCase.deleted_at.is_(None))
                    .order_by(TestCase.id.asc())
                )
            ).all()
        )

        project_result = await self.session.execute(
            update(Project)
            .where(Project.id == project_id, Project.deleted_at.is_(None))
            .values(deleted_at=stamp)
        )
        project_touched = cast("int", getattr(project_result, "rowcount", 0) or 0) > 0

        if project_touched and cascaded_suites:
            await self.session.execute(
                update(Suite)
                .where(Suite.project_id == project_id, Suite.deleted_at.is_(None))
                .values(deleted_at=stamp)
            )
        if project_touched and cascaded_cases:
            await self.session.execute(
                update(TestCase).where(TestCase.id.in_(cascaded_cases)).values(deleted_at=stamp)
            )
        await self.session.flush()
        return project_touched, cascaded_suites, cascaded_cases

    async def restore(self, project_id: str) -> bool:
        """清除项目上的 ``deleted_at`` —— 子项保持墓碑状态。

        当行从已删除变为活跃时返回 ``True``；
        项目不存在或从未被删除时返回 ``False``。
        级联是单向的：子测试集 + 用例必须
        逐个恢复。

        """
        result = await self.session.execute(
            update(Project)
            .where(Project.id == project_id, Project.deleted_at.is_not(None))
            .values(deleted_at=None)
        )
        await self.session.flush()
        return cast("int", getattr(result, "rowcount", 0) or 0) > 0
