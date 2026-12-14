"""Project + Suite 模型（docs/DATA_MODEL.md §3.3）。"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from divine_shared.domain.enums import TestingApproach

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.types import PortableJSON

if TYPE_CHECKING:
    # 在运行时经 SQLAlchemy 的注册表解析；运行时导入会造成
    # workspace ↔ project 循环。
    from divine_db.models.workspace import Workspace  # noqa: TCH004


class Project(Base, TimestampMixin):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2048))
    # M1d：可选的固定冒烟测试集，作为 webhook 触发执行（M1d-16）与
    # autopilot「提升为门禁」（M1d-26）的门禁目标。
    # 外键 ON DELETE SET NULL —— 删除测试集会把该指针置空。
    gating_suite_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("suites.id", ondelete="SET NULL"), nullable=True
    )
    # M1d-5：项目作用域的 MCP 路由覆盖表（优先于工作区覆盖）。
    # 形状与 ``Workspace.mcp_routing_overrides`` 一致：
    # ``{"<target_kind>": "<mcp_provider_name>"}``。
    default_mcp_routing: Mapped[dict[str, Any]] = mapped_column(
        PortableJSON, nullable=False, default=dict, server_default="'{}'"
    )
    # M1d-5：软删除墓碑，由 DELETE /projects/:id 设置
    #（confirmCascade=true 时级联软删除），由
    # POST /projects/:id/restore 清除。列表端点默认过滤 ``deleted_at IS NULL``；
    # 管理员查询通过 ``includeDeleted=true`` 显式包含。保留 30 天后由
    # 硬清理清扫器处理（推迟到 M2+）。
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    workspace: Mapped[Workspace] = relationship("Workspace")
    suites: Mapped[list[Suite]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        foreign_keys="Suite.project_id",
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "slug", name="uq_projects_workspace_slug"),
        # 部分索引 —— 加速仅活跃行的查询（M1d-5）。
        Index(
            "ix_projects_workspace_active",
            "workspace_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


class Suite(Base, TimestampMixin):
    __tablename__ = "suites"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2048))
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    default_testing_approach: Mapped[TestingApproach | None] = mapped_column(
        SAEnum(TestingApproach, name="testing_approach")
    )
    # M1d：测试集作用域的 MCP 路由覆盖表（优先于工作区覆盖）。
    mcp_routing_overrides: Mapped[dict[str, Any]] = mapped_column(
        PortableJSON, nullable=False, default=dict, server_default="'{}'"
    )
    # M1d：软删除墓碑，由 DELETE /suites/:id 设置（confirmCascade=true 时
    # 级联软删除），由 POST /suites/:id/restore 清除。
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    project: Mapped[Project] = relationship(back_populates="suites", foreign_keys=[project_id])

    __table_args__ = (
        Index("ix_suites_project_id", "project_id"),
        # 部分索引 —— 加速仅活跃行的查询（M1d-4）。
        Index(
            "ix_suites_project_active",
            "project_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )
