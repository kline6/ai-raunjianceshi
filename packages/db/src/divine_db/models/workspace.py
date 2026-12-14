"""Workspace 模型 —— 顶层租户边界（docs/DATA_MODEL.md §3.2）。"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.types import PortableJSON

if TYPE_CHECKING:
    # 运行时经 SQLAlchemy 的类注册表解析（``relationship("Membership", ...)``
    # 里是字符串）；在此运行时导入会造成
    # workspace ↔ tenancy 循环。
    from divine_db.models.tenancy import Membership  # noqa: TCH004


class Workspace(Base, TimestampMixin):
    """Workspace = 顶层租户边界。"""

    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    region: Mapped[str] = mapped_column(String(32), default="ap-southeast-1", nullable=False)

    # M1d：按 MCP_PLUGINS §4.1 的工作区级 MCP 路由覆盖表。
    # 形状：{"<target_kind>": "<mcp_provider_name>"}。
    mcp_routing_overrides: Mapped[dict[str, Any]] = mapped_column(
        PortableJSON, nullable=False, default=dict, server_default="'{}'"
    )

    # M1d-28：``DELETE /workspaces/:id`` 的软删除墓碑。设置后读请求
    # 立刻短路，于是 FE 立即隐藏该工作区，同时异步 ``workspace_cleanup``
    # ARQ 任务拆除依赖行。
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    memberships: Mapped[list[Membership]] = relationship(
        "Membership", back_populates="workspace", cascade="all, delete-orphan"
    )
