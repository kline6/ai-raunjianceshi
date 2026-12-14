"""邀请业务逻辑。"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi_users.password import PasswordHelper
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import write_audit
from divine_db.models.invitation import Invitation
from divine_db.models.tenancy import Membership
from divine_db.models.user import User
from divine_db.repositories.invitations import InvitationRepository
from divine_db.repositories.workspace_members import WorkspaceMembershipRepo
from divine_shared.domain.enums import Role

ALLOWED_INVITE_ROLES = {Role.ADMIN, Role.QA, Role.VIEWER}


class InvitationError(Exception):
    """邀请服务的基础错误。"""


class InvitationForbiddenError(InvitationError):
    """调用方无法管理该工作区的邀请。"""


class InvitationConflictError(InvitationError):
    """目标已是成员，因此无法创建邀请。"""


class InvitationNotFoundError(InvitationError):
    """邀请 / 令牌未找到或已失效。"""


class InvitationEmailMismatchError(InvitationError):
    """接受邀请需要被邀请的邮箱——链接是个人的。"""


@dataclass(frozen=True)
class InvitationLink:
    invitation: Invitation
    raw_token: str
    link: str


@dataclass(frozen=True)
class AcceptOutcome:
    """接受邀请的结果。"""

    user: User
    """The account the invitation resolved to."""

    issues_session: bool
    """True when the caller authenticated as this user now (fresh account or
    claimed placeholder) — a session cookie may be issued. False when the
    email already belongs to an active account: the invitee must sign in with
    their existing credentials instead."""

    invitation: Invitation | None = None


def hash_token(token: str) -> str:
    """返回 bearer 令牌的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_invite_token() -> str:
    """生成 URL 安全的邀请令牌。"""
    return secrets.token_urlsafe(32)


class InvitationService:
    """工作区邀请工作流。"""

    def __init__(self, session: AsyncSession, *, web_url: str, ttl_hours: int) -> None:
        self.session = session
        self.web_url = web_url.rstrip("/")
        self.ttl_hours = ttl_hours
        self.repo = InvitationRepository(session)
        self.memberships = WorkspaceMembershipRepo(session)

    async def _ensure_manager(self, workspace_id: str, user: User) -> Membership | None:
        if user.is_superuser:
            return None
        membership = await self.memberships.get(workspace_id, user.id)
        if membership is None or membership.role not in {Role.ADMIN, Role.OWNER}:
            raise InvitationForbiddenError
        return membership

    @staticmethod
    def _is_placeholder_account(user: User) -> bool:
        """由「按邮箱添加成员」创建的行：未激活、未验证，且
                携带 :func:`create_placeholder_user` 那个不可用的 ``!`` 前缀哈希。
                永远不是真实可登录的账号——在判断某邮箱「是否已有账号」
                以决定邀请 UX（自动补全、应用内批准）时可以安全忽略它。
        """
        return user.hashed_password.startswith("!") and not user.is_active and not user.is_verified

    async def lookup_user(self, *, workspace_id: str, email: str, actor: User) -> str | None:
        """返回 ``email`` 对应的真实注册账号的显示名。

                不存在账号，或唯一匹配是未被领取的
                占位账号时返回 ``None``。门禁与邀请创建相同（``_ensure_manager``），
                使这里永远不成为与工作区无关的邮箱预言机：它告诉管理员的东西
                他本来发一次邀请就能知道。
        """
        await self._ensure_manager(workspace_id, actor)
        user = await self.memberships.find_user_by_email(email.strip().lower())
        if user is None or self._is_placeholder_account(user):
            return None
        return user.name

    async def create_invitation(
        self, *, workspace_id: str, email: str, role: Role, actor: User
    ) -> InvitationLink:
        await self._ensure_manager(workspace_id, actor)
        if role not in ALLOWED_INVITE_ROLES:
            raise InvitationForbiddenError
        normalized = email.strip().lower()
        existing = await self.memberships.find_user_by_email(normalized)
        if existing is not None:
            membership = await self.memberships.get(workspace_id, existing.id)
            if membership is not None:
                raise InvitationConflictError
        token = new_invite_token()
        invitation = await self.repo.create(
            workspace_id=workspace_id,
            email=normalized,
            role=role,
            token_hash=hash_token(token),
            ttl_hours=self.ttl_hours,
            created_by=actor.id,
        )
        await write_audit(
            self.session,
            workspace_id=workspace_id,
            user_id=str(actor.id),
            action="invitation.create",
            resource_type="invitation",
            resource_id=invitation.id,
            metadata={"email": invitation.email, "role": role.value},
        )
        await self.session.flush()
        return InvitationLink(invitation=invitation, raw_token=token, link=self._link(token))

    async def list_invitations(self, *, workspace_id: str, actor: User) -> list[Invitation]:
        await self._ensure_manager(workspace_id, actor)
        return await self.repo.list_for_workspace(workspace_id)

    async def list_my_invitations(self, *, actor: User) -> list[Invitation]:
        """发给 ``actor`` 邮箱的待处理邀请，跨工作区。

                支撑应用内「待处理邀请」界面（收件箱，M1e-9）：``actor``
                尚不是目标工作区的成员，因此这不可能是
                像 :meth:`list_invitations` 那样按工作区作用域的读取。
        """
        return await self.repo.list_for_email(actor.email)

    async def validate_token(self, token: str) -> Invitation:
        invitation = await self.repo.get_active_by_token_hash(hash_token(token))
        if invitation is None:
            raise InvitationNotFoundError
        return invitation

    async def revoke(self, *, invitation_id: str, actor: User) -> Invitation:
        invitation = await self.repo.get_by_id(invitation_id)
        if invitation is None:
            raise InvitationNotFoundError
        await self._ensure_manager(invitation.workspace_id, actor)
        await self.repo.revoke(invitation)
        await write_audit(
            self.session,
            workspace_id=invitation.workspace_id,
            user_id=str(actor.id),
            action="invitation.revoke",
            resource_type="invitation",
            resource_id=invitation.id,
            metadata={"email": invitation.email},
        )
        await self.session.flush()
        return invitation

    async def resend(self, *, invitation_id: str, actor: User) -> InvitationLink:
        invitation = await self.repo.get_by_id(invitation_id)
        if invitation is None:
            raise InvitationNotFoundError
        await self._ensure_manager(invitation.workspace_id, actor)
        token = new_invite_token()
        await self.repo.resend(invitation, token_hash=hash_token(token), ttl_hours=self.ttl_hours)
        await write_audit(
            self.session,
            workspace_id=invitation.workspace_id,
            user_id=str(actor.id),
            action="invitation.resend",
            resource_type="invitation",
            resource_id=invitation.id,
            metadata={"email": invitation.email},
        )
        await self.session.flush()
        return InvitationLink(invitation=invitation, raw_token=token, link=self._link(token))

    async def update_role(self, *, invitation_id: str, role: Role, actor: User) -> Invitation:
        invitation = await self.repo.get_by_id(invitation_id)
        if invitation is None:
            raise InvitationNotFoundError
        now = datetime.now(tz=UTC)
        if (
            invitation.accepted_at is not None
            or invitation.revoked_at is not None
            or invitation.declined_at is not None
            or invitation.expires_at <= now
        ):
            raise InvitationConflictError("Invitation is no longer pending.")
        membership = await self._ensure_manager(invitation.workspace_id, actor)
        if (
            role is Role.OWNER
            and not actor.is_superuser
            and (membership is None or membership.role is not Role.OWNER)
        ):
            raise InvitationForbiddenError
        await self.repo.update_role(invitation, role)
        await write_audit(
            self.session,
            workspace_id=invitation.workspace_id,
            user_id=str(actor.id),
            action="invitation.update_role",
            resource_type="invitation",
            resource_id=invitation.id,
            metadata={"role": role.value, "email": invitation.email},
        )
        await self.session.flush()
        return invitation

    async def accept(self, *, token: str, email: str, name: str, password: str) -> AcceptOutcome:
        """接受一次个人邀请。

                ``email`` 必须等于被邀请的地址：链接是个人的，
                而它创建 / 领取的账号以该地址为键。没有这项
                检查，任何持转发链接的人都能注册（或接管）成
                被邀请者——即上报的「B 被记录成 A」事故。

                该邮箱的活跃账号在这里**绝不**被修改（不改密码、
                不激活）：接受邀请只是把你连到工作区，它不
                证明你拥有该账号。只有全新账号或未激活
                占位账号（由直接添加成员创建、不可用的 ``!`` 前缀
                哈希）才能用链接中的密码领取。
        """
        invitation = await self.validate_token(token)
        normalized = email.strip().lower()
        if normalized != invitation.email.lower():
            raise InvitationEmailMismatchError

        existing = await self.session.scalar(
            select(User).where(func.lower(User.email) == invitation.email.lower())
        )
        # 可领取的占位账号**只能**是「按邮箱添加成员」创建的行：
        # 未激活、未验证，且携带不可用的 ``!`` 前缀哈希
        # （``create_placeholder_user``）。合法但被禁用的账号，或
        # 仍在等待验证的活跃账号，都有真实密码哈希，
        # 必须走既有的已有账号登录路径。
        placeholder = existing is not None and self._is_placeholder_account(existing)
        if existing is None:
            user = User(
                id=uuid.uuid4(),
                email=invitation.email,
                hashed_password=PasswordHelper().hash(password),
                is_active=True,
                is_superuser=False,
                is_verified=True,
                name=name.strip(),
            )
            self.session.add(user)
            await self.session.flush()
            issues_session = True
        elif placeholder:
            user = existing
            user.is_active = True
            user.is_verified = True
            user.hashed_password = PasswordHelper().hash(password)
            user.must_change_password = False
            if not user.name:
                user.name = name.strip()
            issues_session = True
        else:
            # 活跃账号：挂上成员关系，但要求登录——
            # 接受邀请不得重置或重新激活该账号。
            user = existing
            issues_session = False
            if not user.name:
                user.name = name.strip()
        membership = await self.memberships.get(invitation.workspace_id, user.id)
        if membership is None:
            self.session.add(
                Membership(
                    workspace_id=invitation.workspace_id,
                    user_id=user.id,
                    role=invitation.role,
                )
            )
        await self.repo.mark_accepted(invitation)
        await write_audit(
            self.session,
            workspace_id=invitation.workspace_id,
            user_id=str(user.id),
            action="invitation.accept",
            resource_type="invitation",
            resource_id=invitation.id,
            metadata={"role": invitation.role.value},
        )
        await self.session.flush()
        return AcceptOutcome(user=user, issues_session=issues_session, invitation=invitation)

    async def approve(self, *, invitation_id: str, actor: User) -> Membership:
        """由已认证的被邀请者批准一条待处理邀请。

                :meth:`accept` 的应用内对应物：无令牌、无密码、
                没有「设置你的名字」的弯路——调用方已有真实会话。
                邮箱匹配检查与 :meth:`accept` 对令牌路径强制的
                是同一不变量（M1e 安全修复）：只有被邀请的地址
                能领取它，且是针对**已认证**用户检查，
                不是任何客户端提供的东西。
        """
        invitation = await self.repo.get_active_by_id(invitation_id)
        if invitation is None:
            raise InvitationNotFoundError
        if actor.email.strip().lower() != invitation.email.lower():
            raise InvitationEmailMismatchError
        membership = await self.memberships.get(invitation.workspace_id, actor.id)
        if membership is None:
            membership = Membership(
                workspace_id=invitation.workspace_id,
                user_id=actor.id,
                role=invitation.role,
            )
            self.session.add(membership)
        await self.repo.mark_accepted(invitation)
        await write_audit(
            self.session,
            workspace_id=invitation.workspace_id,
            user_id=str(actor.id),
            action="invitation.approve",
            resource_type="invitation",
            resource_id=invitation.id,
            metadata={"role": invitation.role.value},
        )
        await self.session.flush()
        return membership

    async def decline(self, *, invitation_id: str, actor: User) -> Invitation:
        """由已认证的被邀请者拒绝一条待处理邀请。"""
        invitation = await self.repo.get_active_by_id(invitation_id)
        if invitation is None:
            raise InvitationNotFoundError
        if actor.email.strip().lower() != invitation.email.lower():
            raise InvitationEmailMismatchError
        await self.repo.mark_declined(invitation)
        await write_audit(
            self.session,
            workspace_id=invitation.workspace_id,
            user_id=str(actor.id),
            action="invitation.decline",
            resource_type="invitation",
            resource_id=invitation.id,
            metadata={"role": invitation.role.value},
        )
        await self.session.flush()
        return invitation

    def _link(self, token: str) -> str:
        return f"{self.web_url}/accept-invite?token={token}"
