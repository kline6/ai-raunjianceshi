"""邀请仓储。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from divine_db.models.invitation import Invitation

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_shared.domain.enums import Role


class InvitationRepository:
    """有状态邀请的读/写。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        workspace_id: str,
        email: str,
        role: Role,
        token_hash: str,
        ttl_hours: int,
        created_by: uuid.UUID | None,
    ) -> Invitation:
        row = Invitation(
            workspace_id=workspace_id,
            email=email.lower(),
            role=role,
            token_hash=token_hash,
            expires_at=datetime.now(tz=UTC) + timedelta(hours=ttl_hours),
            created_by=created_by,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_for_workspace(self, workspace_id: str) -> list[Invitation]:
        rows = await self.session.scalars(
            select(Invitation)
            .where(Invitation.workspace_id == workspace_id)
            .order_by(Invitation.created_at.desc())
        )
        return list(rows.all())

    async def get_by_id(self, invitation_id: str) -> Invitation | None:
        row: Invitation | None = await self.session.scalar(
            select(Invitation)
            .where(Invitation.id == invitation_id)
            .options(selectinload(Invitation.workspace))
        )
        return row

    async def get_active_by_token_hash(self, token_hash: str) -> Invitation | None:
        now = datetime.now(tz=UTC)
        row: Invitation | None = await self.session.scalar(
            select(Invitation)
            .where(
                Invitation.token_hash == token_hash,
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
                # 已在应用内拒绝的被邀请人，不能还能通过原始邮件链接的
                # 旧副本被认领。
                Invitation.declined_at.is_(None),
                Invitation.expires_at > now,
            )
            .options(selectinload(Invitation.workspace))
        )
        return row

    async def get_active_by_id(self, invitation_id: str) -> Invitation | None:
        """仅在 ``invitation_id`` 仍可操作时加载它。

        与 :meth:`get_active_by_token_hash` 的活动窗口一致，
        于是批准/拒绝看到与过期/失效令牌相同的「未找到」
        结果 —— 不需要另一个要同步的状态机。

        """
        now = datetime.now(tz=UTC)
        row: Invitation | None = await self.session.scalar(
            select(Invitation)
            .where(
                Invitation.id == invitation_id,
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
                Invitation.declined_at.is_(None),
                Invitation.expires_at > now,
            )
            .options(selectinload(Invitation.workspace), selectinload(Invitation.creator))
        )
        return row

    async def list_for_email(self, email: str) -> list[Invitation]:
        """发给 ``email`` 的待处理邀请，跨所有工作区。

        供应用内「待处理邀请」界面使用（Inbox，M1e-9）：
        收件人还不是目标工作区的成员，所以这里有意
        不按工作区作用域。

        """
        now = datetime.now(tz=UTC)
        rows = await self.session.scalars(
            select(Invitation)
            .where(
                func.lower(Invitation.email) == email.lower(),
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
                Invitation.declined_at.is_(None),
                Invitation.expires_at > now,
            )
            .options(selectinload(Invitation.workspace), selectinload(Invitation.creator))
            .order_by(Invitation.created_at.desc())
        )
        return list(rows.all())

    async def mark_declined(self, invitation: Invitation) -> None:
        invitation.declined_at = datetime.now(tz=UTC)
        await self.session.flush()

    async def revoke(self, invitation: Invitation) -> None:
        invitation.revoked_at = datetime.now(tz=UTC)
        await self.session.flush()

    async def resend(self, invitation: Invitation, *, token_hash: str, ttl_hours: int) -> None:
        invitation.token_hash = token_hash
        invitation.expires_at = datetime.now(tz=UTC) + timedelta(hours=ttl_hours)
        invitation.revoked_at = None
        await self.session.flush()

    async def mark_accepted(self, invitation: Invitation) -> None:
        invitation.accepted_at = datetime.now(tz=UTC)
        await self.session.flush()

    async def update_role(self, invitation: Invitation, role: Role) -> Invitation:
        invitation.role = role
        await self.session.flush()
        return invitation
