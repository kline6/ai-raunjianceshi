"""Requirement 仓储。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import func, select
from divine_db.models.case import TestCase
from divine_db.models.defect import Defect
from divine_db.models.project import Project
from divine_db.models.requirement import Requirement, RequirementLink
from divine_db.public_id import set_workspace_id
from divine_db.repositories.base import AsyncRepository

if TYPE_CHECKING:
    from collections.abc import Sequence


class RequirementCreate(BaseModel):
    project_id: str
    title: str
    # 可选：由 ``before_insert`` 监听器从按工作区的 ``REQ``
    # 序列填充（divine_db.public_id）。
    public_id: str | None = None
    description: str | None = None
    source: str | None = None
    external_url: str | None = None


class RequirementUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    source: str | None = None
    external_url: str | None = None


class RequirementRepo(AsyncRepository[Requirement, RequirementCreate, RequirementUpdate]):
    model = Requirement

    async def create(  # type: ignore[override]
        self, dto: RequirementCreate, *, workspace_id: str
    ) -> Requirement:
        """创建需求，把 ``public_id`` 交给 ``before_insert`` 监听器。

        关于这个 LSP 覆写的理由见 :meth:`TestCaseRepo.create`。

        """
        row = Requirement(**dto.model_dump(exclude_unset=True), workspace_id=workspace_id)
        set_workspace_id(row, workspace_id)
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_by_project(self, project_id: str) -> Sequence[Requirement]:
        """某项目的活跃需求，最新在前。"""
        stmt = (
            select(Requirement)
            .where(Requirement.project_id == project_id)
            .where(Requirement.deleted_at.is_(None))
            .order_by(Requirement.created_at.desc(), Requirement.id.desc())
        )
        return (await self.session.scalars(stmt)).all()

    async def with_links(self, req_id: str) -> Sequence[RequirementLink]:
        stmt = select(RequirementLink).where(RequirementLink.requirement_id == req_id)
        return (await self.session.scalars(stmt)).all()

    async def list_by_project_paginated(
        self,
        project_id: str,
        *,
        cursor: tuple[datetime, str] | None = None,
        limit: int = 20,
        include_deleted: bool = False,
    ) -> tuple[Sequence[Requirement], tuple[datetime, str] | None]:
        """某项目需求的 keyset 页（最新在前，id 破平）。

        ``include_deleted=False``（默认）隐藏软删除行 —— 供
        公开 LIST 端点使用。``True`` 保留给仅管理员的 ``?includeDeleted``
        查询参数（M1d-6 范围之外）。

        """
        # ``list_paginated`` 不支持按调用组合 WHERE；这里内联构造
        # 查询，以便追加 ``deleted_at IS NULL``（命中
        # M1d-6 的部分索引 ``ix_requirements_project_active``）。
        from sqlalchemy import tuple_

        stmt = select(Requirement).where(Requirement.project_id == project_id)
        if not include_deleted:
            stmt = stmt.where(Requirement.deleted_at.is_(None))
        if cursor is not None:
            stmt = stmt.where(tuple_(Requirement.created_at, Requirement.id) < cursor)
        stmt = stmt.order_by(Requirement.created_at.desc(), Requirement.id.desc()).limit(limit + 1)
        rows = list((await self.session.scalars(stmt)).all())
        return self._paginate(rows, limit)

    async def link_counts(self, requirement_ids: Sequence[str]) -> dict[str, int]:
        """把需求 id 映射到关联用例数（一次分组查询）。"""
        if not requirement_ids:
            return {}
        stmt = (
            select(RequirementLink.requirement_id, func.count(RequirementLink.case_id))
            .where(RequirementLink.requirement_id.in_(requirement_ids))
            .group_by(RequirementLink.requirement_id)
        )
        counts: dict[str, int] = {}
        for req_id, count in (await self.session.execute(stmt)).all():
            counts[req_id] = count
        return counts

    # ------------------------------------------------------------------
    # M1d-6 写入辅助方法
    # ------------------------------------------------------------------

    async def update_metadata(self, req_id: str, dto: RequirementUpdate) -> Requirement | None:
        """打补丁到元数据；只有 ``model_dump(exclude_unset=True)`` 的键生效。"""
        row = await self.get_by_id(req_id)
        if row is None or row.deleted_at is not None:
            return None
        for field, value in dto.model_dump(exclude_unset=True).items():
            setattr(row, field, value)
        await self.session.flush()
        return row

    async def mark_deleted(self, req_id: str, *, deleted_at: datetime | None = None) -> bool:
        """把 ``deleted_at`` 设为 NOW()；存在且原本活跃的行返回 ``True``。"""
        row = await self.get_by_id(req_id)
        if row is None or row.deleted_at is not None:
            return False
        row.deleted_at = deleted_at if deleted_at is not None else datetime.now(tz=UTC)
        await self.session.flush()
        return True

    async def clear_deleted(self, req_id: str) -> bool:
        """清除 ``deleted_at`` 墓碑（恢复）；幂等。"""
        row = await self.get_by_id(req_id)
        if row is None:
            return False
        if row.deleted_at is not None:
            row.deleted_at = None
            await self.session.flush()
        return True

    async def get_workspace_id(self, req_id: str) -> str | None:
        """经其父项目解析需求的工作区 id。

        供跨工作区链接守卫使用（``CROSS_WORKSPACE_LINK``）。需求
        不存在时返回 ``None``。

        """
        stmt = (
            select(Project.workspace_id)
            .join(Requirement, Requirement.project_id == Project.id)
            .where(Requirement.id == req_id)
        )
        result = await self.session.scalar(stmt)
        return result

    # --- 链接辅助方法 --------------------------------------------------

    async def find_link(self, req_id: str, case_id: str) -> RequirementLink | None:
        """查找 ``(requirement_id, case_id)`` 的关联行。"""
        stmt = select(RequirementLink).where(
            RequirementLink.requirement_id == req_id,
            RequirementLink.case_id == case_id,
        )
        result: RequirementLink | None = await self.session.scalar(stmt)
        return result

    async def create_link(self, req_id: str, case_id: str) -> RequirementLink:
        """插入一行 ``RequirementLink``。调用方必须先强制 ws/作用域。"""
        link = RequirementLink(requirement_id=req_id, case_id=case_id)
        self.session.add(link)
        await self.session.flush()
        return link

    async def delete_link(self, req_id: str, case_id: str) -> bool:
        """删除一行链接；删掉了一行时返回 ``True``。"""
        link = await self.find_link(req_id, case_id)
        if link is None:
            return False
        await self.session.delete(link)
        await self.session.flush()
        return True

    async def linked_case_public_ids(self, requirement_id: str) -> list[str]:
        """与需求关联的用例的公共 id（例如 ``TC-1045``）。"""
        stmt = (
            select(TestCase.public_id)
            .join(RequirementLink, RequirementLink.case_id == TestCase.id)
            .where(RequirementLink.requirement_id == requirement_id)
            .order_by(TestCase.public_id.asc())
        )
        return list((await self.session.scalars(stmt)).all())

    async def linked_defect_public_ids(self, requirement_id: str) -> list[str]:
        """``requirement_id`` 指向本需求的缺陷的公共 id。"""
        stmt = (
            select(Defect.public_id)
            .where(Defect.requirement_id == requirement_id)
            .order_by(Defect.public_id.asc())
        )
        return list((await self.session.scalars(stmt)).all())

    async def links_by_project(self, project_id: str) -> Sequence[RequirementLink]:
        """某项目全部需求的需求->用例链接（矩阵构建用）。"""
        stmt = (
            select(RequirementLink)
            .join(Requirement, Requirement.id == RequirementLink.requirement_id)
            .where(Requirement.project_id == project_id)
        )
        return (await self.session.scalars(stmt)).all()
