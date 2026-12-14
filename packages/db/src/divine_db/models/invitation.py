"""工作区邀请模型，用于仅限邀请的入驻流程。"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from divine_shared.domain.enums import Role

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.models.user import User
from divine_db.models.workspace import Workspace


class Invitation(Base, TimestampMixin):
    """邀请令牌的有状态元数据。

    原始令牌从不落库；``token_hash`` 是原始令牌的 SHA-256。

    """

    __tablename__ = "invitations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[Role] = mapped_column(SAEnum(Role, name="role"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 由被邀请的既有账号持有人通过应用内批准/拒绝（M1e-9）放弃时
    # 设置，而不是管理员撤销。与 ``revoked_at`` 分开，于是
    # UI/审计轨迹能分辨「管理员收回」与「被邀请人拒绝」
    # 两种情形。
    declined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    workspace: Mapped[Workspace] = relationship()
    creator: Mapped[User | None] = relationship()

    __table_args__ = (
        Index("ix_invitations_workspace_id", "workspace_id"),
        Index("ix_invitations_email", "email"),
        Index("ix_invitations_token_hash", "token_hash"),
    )
