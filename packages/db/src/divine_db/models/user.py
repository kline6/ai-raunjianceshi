"""FastAPI-Users 的 User + OAuth 账号模型。

对齐说明（M1a Task 2a）：
  ``users`` 表由 FastAPI-Users 拥有 —— 基类
  ``SQLAlchemyBaseUserTableUUID`` 提供 ``id (UUID, PK)``、``email``、
  ``hashed_password``、``is_active``、``is_superuser``、``is_verified``。M0
  迁移了那张基表。M1a 以增量方式*扩展*它，加入 Divine 的列
  ``name``、``avatar_url``、``created_at``、``updated_at`` —— 我们**不**新建
  第二张 users 表。因为 ``users.id`` 是 **UUID**，所有指向它的外键
  （``memberships.user_id``、``test_cases.owner_id``、``defects.assignee_id``、
  ``agent_sessions.user_id``、``audit_logs.user_id``、``generator_runs`` /
  ``code_exports.user_id``）都声明为 ``UUID`` —— 而不是其它所有主键用的 cuid2
  ``String``。

"""

import uuid
from datetime import datetime

from fastapi_users_db_sqlalchemy import (
    SQLAlchemyBaseOAuthAccountTableUUID,
    SQLAlchemyBaseUserTableUUID,
)
from fastapi_users_db_sqlalchemy.generics import GUID
from sqlalchemy import Boolean, DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column, relationship

from divine_db.base import Base


class _SQLiteUserGUID(GUID):
    """Match SQLAlchemy's 32-character UUID foreign keys; keep UUID/str lookup support."""

    cache_ok = True

    def process_bind_param(self, value: object, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return value.hex if isinstance(value, uuid.UUID) else uuid.UUID(str(value)).hex


class User(SQLAlchemyBaseUserTableUUID, Base):
    """Divine 用户。按 FastAPI-Users SQLAlchemy 适配器的要求使用 UUID 主键。"""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(  # type: ignore[assignment]
        GUID().with_variant(_SQLiteUserGUID(), "sqlite"), primary_key=True, default=uuid.uuid4
    )

    # Divine 专有字段，叠加在 FastAPI-Users 基类之上。
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    oauth_accounts: Mapped[list["OAuthAccount"]] = relationship(
        "OAuthAccount", lazy="joined", cascade="all, delete-orphan"
    )


class OAuthAccount(SQLAlchemyBaseOAuthAccountTableUUID, Base):
    """关联到 User 的 OAuth 账号。"""

    __tablename__ = "oauth_accounts"

    # 覆盖基类的 user_id：基类的外键指向 "user.id"（单数），
    # 而我们的 users 表是复数。类型必须是 uuid.UUID，因为 users.id 是 GUID。
    user_id: Mapped[uuid.UUID] = mapped_column(  # type: ignore[assignment]
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
