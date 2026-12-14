"""Defect 仓储：带过滤的 keyset 列表 + 合成时间线。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from divine_db.models.audit import AuditLog
from divine_db.models.case import TestCase
from divine_db.models.defect import Defect, ExternalIssue
from divine_db.models.project import Suite
from divine_db.models.requirement import Requirement
from divine_db.models.run import Run
from divine_db.public_id import set_workspace_id
from divine_db.repositories.base import AsyncRepository
from divine_shared.domain.enums import DefectStatus, DiagnosisKind, Severity
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select

if TYPE_CHECKING:
    from collections.abc import Sequence


# 看板与发布就绪度均应计入待处理和处理中的缺陷。
_UNRESOLVED_STATUSES = (DefectStatus.OPEN, DefectStatus.IN_PROGRESS)


class DefectCreate(BaseModel):
    workspace_id: str
    title: str
    severity: Severity
    created_by: str
    # 可选：由 ``before_insert`` 监听器从按工作区的 ``SUIT``
    # 序列填充（divine_db.public_id）。
    public_id: str | None = None
    description: str | None = None
    status: DefectStatus = DefectStatus.OPEN
    component: str | None = None
    test_case_id: str | None = None
    run_id: str | None = None
    requirement_id: str | None = None
    agent_diagnosis_kind: DiagnosisKind = DiagnosisKind.MANUAL_TRIAGE


class DefectUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    severity: Severity | None = None
    status: DefectStatus | None = None
    component: str | None = None
    assignee_id: uuid.UUID | None = None
    resolved_at: datetime | None = None


class DefectTimelineEntry(BaseModel):
    """缺陷历史中的一个有序事件（创建 + 每一条审计行）。"""

    at: datetime
    action: str
    actor_id: uuid.UUID | None = None

    @field_validator("at")
    @classmethod
    def _utc_time(cls, value: datetime) -> datetime:
        # SQLite 读回的审计时间没有 tzinfo。缺陷创建时间已是 UTC。
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class DefectRepo(AsyncRepository[Defect, DefectCreate, DefectUpdate]):
    model = Defect

    async def has_auto_filed(
        self, run_id: str, case_id: str, *, exclude_id: str | None = None
    ) -> bool:
        """按自动登记索引的键查重。排除人工记录并保留已关闭缺陷的占位。"""
        stmt = select(Defect.id).where(
            Defect.run_id == run_id,
            Defect.test_case_id == case_id,
            Defect.created_by == "system",
        )
        if exclude_id is not None:
            stmt = stmt.where(Defect.id != exclude_id)
        return await self.session.scalar(stmt.limit(1)) is not None

    async def get_in_workspace(self, workspace_id: str, ref: str) -> Defect | None:
        return await self.session.scalar(
            select(Defect).where(
                Defect.workspace_id == workspace_id,
                (Defect.id == ref) | (Defect.public_id == ref),
            )
        )

    async def create(self, dto: DefectCreate) -> Defect:
        """创建缺陷，把 ``public_id`` 交给 ``before_insert`` 监听器。

        工作区上下文就在 DTO 本身（``Defect.workspace_id`` 是
        映射列，与其它三个实体不同）—— 但监听器从瞬态属性
        读取它，所以我们仍显式挂上。关于 LSP 覆写的
        理由见 :meth:`TestCaseRepo.create`。

        """
        row = Defect(**dto.model_dump(exclude_unset=True))
        set_workspace_id(row, dto.workspace_id)
        self.session.add(row)
        await self.session.flush()
        return row

    async def apply_update(self, defect: Defect, dto: DefectUpdate) -> Defect:
        """就地应用 :class:`DefectUpdate` 到 ``defect`` 并 flush。

        只有 DTO 上显式设置的字段才会变更 —— ``model_dump`` 配
        ``exclude_unset=True`` 区分「字段缺失」与「显式
        null」。返回同一行（便于链式调用）。
        事务由调用方持有。

        """
        payload = dto.model_dump(exclude_unset=True)
        for field, value in payload.items():
            setattr(defect, field, value)
        await self.session.flush()
        return defect

    async def list_by_workspace(
        self,
        workspace_id: str,
        *,
        project_id: str | None = None,
        status: DefectStatus | None = None,
        severity: Severity | None = None,
        assignee_id: uuid.UUID | None = None,
        component: str | None = None,
        cursor: tuple[datetime, str] | None = None,
        limit: int = 20,
    ) -> tuple[Sequence[Defect], tuple[datetime, str] | None]:
        stmt = select(Defect).where(Defect.workspace_id == workspace_id)
        if project_id is not None:
            stmt = stmt.where(self._effective_project() == project_id)
        if status is not None:
            stmt = stmt.where(Defect.status == status)
        if severity is not None:
            stmt = stmt.where(Defect.severity == severity)
        if assignee_id is not None:
            stmt = stmt.where(Defect.assignee_id == assignee_id)
        if component is not None:
            stmt = stmt.where(Defect.component == component)
        if cursor is not None:
            cursor_ts, cursor_id = cursor
            stmt = stmt.where(
                (Defect.created_at < cursor_ts)
                | ((Defect.created_at == cursor_ts) & (Defect.id < cursor_id))
            )
        stmt = stmt.order_by(Defect.created_at.desc(), Defect.id.desc()).limit(limit + 1)

        rows = list((await self.session.scalars(stmt)).all())
        if len(rows) > limit:
            page = rows[:limit]
            last = page[-1]
            next_cursor: tuple[datetime, str] | None = (last.created_at, last.id)
        else:
            page = rows
            next_cursor = None
        return page, next_cursor

    @staticmethod
    def _effective_project():
        run_project = select(Run.project_id).where(Run.id == Defect.run_id).scalar_subquery()
        case_project = (
            select(Suite.project_id)
            .join(TestCase, TestCase.suite_id == Suite.id)
            .where(TestCase.id == Defect.test_case_id)
            .scalar_subquery()
        )
        requirement_project = (
            select(Requirement.project_id)
            .where(Requirement.id == Defect.requirement_id)
            .scalar_subquery()
        )
        # Keep a legacy record with inconsistent links in at most one project.
        return func.coalesce(run_project, case_project, requirement_project)

    async def count_open(
        self, workspace_id: str, *, severity: Severity | None = None, project_id: str | None = None
    ) -> int:
        """按可选的严重度过滤并统计工作区内未解决的缺陷。"""
        stmt = (
            select(func.count())
            .select_from(Defect)
            .where(
                Defect.workspace_id == workspace_id,
                Defect.status.in_(_UNRESOLVED_STATUSES),
            )
        )
        if severity is not None:
            stmt = stmt.where(Defect.severity == severity)
        if project_id is not None:
            stmt = stmt.where(self._effective_project() == project_id)
        result = await self.session.scalar(stmt)
        return result or 0

    async def list_open_by_severity(
        self, workspace_id: str, severity: Severity
    ) -> Sequence[Defect]:
        """按严重度列出未解决的缺陷用于发布就绪检查。"""
        stmt = (
            select(Defect)
            .where(
                Defect.workspace_id == workspace_id,
                Defect.status.in_(_UNRESOLVED_STATUSES),
                Defect.severity == severity,
            )
            .order_by(Defect.public_id.asc())
        )
        return (await self.session.scalars(stmt)).all()

    async def resolve_link_public_ids(
        self, defect: Defect
    ) -> tuple[str | None, str | None, str | None]:
        """返回 ``(case_public_id, run_public_id, requirement_public_id)``。

        对应外键未设置时各自为 ``None``。每个已存在的关联一次标量查询 ——
        最多三次，且只为已设置的外键。

        """
        case_public: str | None = None
        run_public: str | None = None
        req_public: str | None = None
        if defect.test_case_id is not None:
            case_public = await self.session.scalar(
                select(TestCase.public_id).where(TestCase.id == defect.test_case_id)
            )
        if defect.run_id is not None:
            run_public = await self.session.scalar(
                select(Run.public_id).where(Run.id == defect.run_id)
            )
        if defect.requirement_id is not None:
            req_public = await self.session.scalar(
                select(Requirement.public_id).where(Requirement.id == defect.requirement_id)
            )
        return case_public, run_public, req_public

    async def list_by_requirement_project(self, project_id: str) -> Sequence[Defect]:
        """``requirement_id`` 指向本项目内需求的缺陷。

        供可追溯性矩阵使用 —— ``defects`` 数组列出通过项目需求
        关联到的每一个缺陷。

        """
        stmt = (
            select(Defect)
            .join(Requirement, Requirement.id == Defect.requirement_id)
            .where(Requirement.project_id == project_id)
            .order_by(Defect.public_id.asc())
        )
        return (await self.session.scalars(stmt)).all()

    async def get_external_issues(self, defect_id: str) -> Sequence[ExternalIssue]:
        """某缺陷的外部问题链接（Jira/Linear 等）。"""
        stmt = (
            select(ExternalIssue)
            .where(ExternalIssue.defect_id == defect_id)
            .order_by(ExternalIssue.synced_at.asc())
        )
        return (await self.session.scalars(stmt)).all()

    async def timeline(self, defect_id: str) -> Sequence[DefectTimelineEntry]:
        """为缺陷合成一条升序的事件时间线。

        第一条是缺陷自身的创建事件；其余是 ``resource_id`` 指向
        该缺陷的 audit_log 行。按 ``created_at`` 升序，
        于是 UI 以最早在前渲染。

        """
        defect = await self.get_by_id(defect_id)
        if defect is None:
            return []
        entries: list[DefectTimelineEntry] = [
            DefectTimelineEntry(at=defect.created_at, action="created")
        ]
        audit_stmt = (
            select(AuditLog)
            .where(AuditLog.resource_id == defect_id)
            .order_by(AuditLog.created_at.asc())
        )
        for log in (await self.session.scalars(audit_stmt)).all():
            entries.append(
                DefectTimelineEntry(at=log.created_at, action=log.action, actor_id=log.user_id)
            )
        entries.sort(key=lambda e: e.at)
        return entries
