"""Membership —— 以角色把 User 关联到 Workspace（docs/DATA_MODEL.md §3.2）。

``user_id`` 是 UUID 外键，因为 ``users.id`` 来自 FastAPI-Users 基表
（见 ``models/user.py``）。``workspace_id`` 与其它主键一样是 cuid2 字符串。

"""

from __future__ import annotations

import uuid

from sqlalchemy import Enum as SAEnum
from sqlalchemy import ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from divine_shared.domain.enums import Role

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.models.user import User
from divine_db.models.workspace import Workspace


class Membership(Base, TimestampMixin):
    __tablename__ = "memberships"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[Role] = mapped_column(SAEnum(Role, name="role"), default=Role.QA, nullable=False)

    workspace: Mapped[Workspace] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship()

    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_memberships_workspace_user"),
        Index("ix_memberships_user_id", "user_id"),
    )
