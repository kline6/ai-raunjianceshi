"""WorkspaceService——读取 + M1d-28 设置/成员/危险区写入。

角色规则（对应 ``docs/API.md §3.1``）：

* ``PATCH /workspaces/:id``（常规）：
  - ``name`` / ``description`` / ``mcp_routing_overrides``
    需要 ``ADMIN`` 或 ``OWNER``。
  - ``slug`` **不可变**——提交它会由路由抛 ``IMMUTABLE_SLUG``（400）
    （DTO 已禁止该字段；路由把 pydantic 422 转成我们的规范信封）。
* ``POST /workspaces/:id/members``：OWNER/ADMIN 可邀请 QA/VIEWER/ADMIN。
  授予 OWNER 要求调用方本身是 OWNER。
* ``PATCH /workspaces/:id/members/:user_id``：门禁同邀请。不得
  把仅剩的唯一 OWNER 降级 → ``SOLE_OWNER_PROTECTED``（400）。
* ``DELETE /workspaces/:id/members/:user_id``：OWNER/ADMIN。允许
  自我移除，除非调用方是唯一 OWNER。
* ``DELETE /workspaces/:id``：仅 OWNER。请求体 ``confirm_slug`` 必须等于
  ``workspace.slug``；不匹配抛 ``CONFIRM_SLUG_MISMATCH``（400）。
  设置 ``deleted_at = now()``（读取随即短路），并由调用方入队
  异步 ``workspace_cleanup`` ARQ 任务。

每次变更都经 :func:`write_audit` 写显式审计行，并
返回 ``(result, ws_event, ws_payload)`` 三元组，使路由可以在提交
*之后*发布 WS 事件（与 :mod:`test_case_service` 相同的模式）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import write_audit
from divine_db.models.tenancy import Membership
from divine_db.models.workspace import Workspace
from divine_db.models.workspace_capability import WorkspaceCapability
from divine_db.repositories.workspace_members import (
    WorkspaceMembershipRepo,
    create_placeholder_user,
)
from divine_db.repositories.workspaces import WorkspaceRepo
from divine_shared.domain.enums import AutonomyLevel, Role
from divine_shared.schemas.responses import WorkspaceOut

from divine_api.deps.scope import TenantContext
from divine_api.utils.slug import slugify

# ``WorkspaceOut``（共享包）覆盖 M1a 列表/详情摘要接口面。
# 设置页「常规」标签的响应携带 ``mcp_routing_overrides``——路由经
# :class:`WorkspaceDetail`（定义在 :mod:`divine_api.schemas.workspace`）序列化它。
# 服务返回 ORM 行，使路由可以挑选与端点匹配的
# 任意 DTO。我们再次导出 :class:`WorkspaceOut`，让调用方可以继续校验
# 读侧响应而无需重新推导 import。
__all__ = [
    "ConfirmSlugMismatchError",
    "ImmutableSlugError",
    "MemberAlreadyExistsError",
    "MemberWriteResult",
    "OwnerGrantRequiresOwnerError",
    "SoleOwnerProtectedError",
    "WorkspaceCreateResult",
    "WorkspaceDeleteResult",
    "WorkspaceOut",
    "WorkspaceService",
    "WorkspaceServiceError",
    "WorkspaceSlugConflictError",
    "WorkspaceWriteResult",
    "create_workspace_for_user",
]


# ---------------------------------------------------------------------------
# 错误哨兵——在路由边界转成 HTTP 信封。
# ---------------------------------------------------------------------------


class WorkspaceServiceError(Exception):
    """服务层业务规则违反的基类。"""

    code: str = "WORKSPACE_ERROR"

    def __init__(self, message: str, *, details: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class ImmutableSlugError(WorkspaceServiceError):
    code = "IMMUTABLE_SLUG"


class OwnerGrantRequiresOwnerError(WorkspaceServiceError):
    code = "OWNER_GRANT_REQUIRES_OWNER"


class SoleOwnerProtectedError(WorkspaceServiceError):
    code = "SOLE_OWNER_PROTECTED"


class ConfirmSlugMismatchError(WorkspaceServiceError):
    code = "CONFIRM_SLUG_MISMATCH"


class MemberAlreadyExistsError(WorkspaceServiceError):
    code = "MEMBER_ALREADY_EXISTS"


class WorkspaceSlugConflictError(WorkspaceServiceError):
    code = "DUPLICATE_WORKSPACE_SLUG"

    def __init__(self, slug: str) -> None:
        super().__init__(
            f"workspace slug {slug!r} is already in use",
            details={"slug": slug},
        )
        self.slug = slug


# ---------------------------------------------------------------------------
# 结果信封——路由在提交后发布 WS 事件。
# ---------------------------------------------------------------------------


@dataclass
class WorkspaceWriteResult:
    workspace: Workspace
    ws_event: str
    ws_payload: dict[str, object]


@dataclass
class MemberWriteResult:
    member_id: uuid.UUID
    email: str
    role: Role
    ws_event: str
    ws_payload: dict[str, object]


@dataclass
class WorkspaceDeleteResult:
    workspace_id: str
    ws_event: str
    ws_payload: dict[str, object]


@dataclass
class WorkspaceCreateResult:
    workspace: Workspace
    ws_event: str
    ws_payload: dict[str, object]


_ADMIN_OR_OWNER: frozenset[Role] = frozenset({Role.ADMIN, Role.OWNER})

# slug 冲突时重试一次 ``-2`` 后缀，再冒泡 409——与
# 项目创建路径同样上限（``project_service._SLUG_RETRY_SUFFIX``）。
_WS_SLUG_RETRY_SUFFIX = "-2"
_WS_SLUG_MAX = 64


async def _next_workspace_slug(repo: WorkspaceRepo, requested: str | None, *, name: str) -> str:
    """选出要写入的 slug：显式 ``requested`` 优先，否则从 ``name`` 推导。

        工作区 slug 全局唯一。从 ``name`` 推导时我们预检
        一次，冲突则追加 ``-2``；显式的 ``requested`` slug 原样采用，
        冲突处理归调用方（冲突会在 flush 时暴露 409）。
    """
    if requested is not None and requested.strip():
        return requested.strip()
    base = slugify(name)
    if await repo.get_by_slug(base) is None:
        return base
    candidate = base + _WS_SLUG_RETRY_SUFFIX
    if len(candidate) > _WS_SLUG_MAX:
        candidate = base[: _WS_SLUG_MAX - len(_WS_SLUG_RETRY_SUFFIX)] + _WS_SLUG_RETRY_SUFFIX
    return candidate


async def create_workspace_for_user(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    name: str,
    slug: str | None,
    region: str | None = None,
) -> WorkspaceCreateResult:
    """创建由 ``user_id`` 拥有的工作区，并种入无 LLM 能力。

        引导路径（``POST /workspaces``）：新注册或被邀请的用户
        没有工作区，因此他们完全通过界面获得第一个工作区的
        途径就是这里。调用方成为 OWNER（使该行立即出现在列表），
        并种入 ``ZERO`` / ``MANUAL`` 的 :class:`WorkspaceCapability`
        ——对应 :func:`divine_api.services.bootstrap.bootstrap_first_install_superadmin`，
        使全新工作区在没有 LLM 配置时也能解析能力。slug 冲突时抛
        :class:`WorkspaceSlugConflictError`（→ 409）。
    """
    repo = WorkspaceRepo(session)
    resolved_slug = await _next_workspace_slug(repo, slug, name=name)
    workspace = Workspace(slug=resolved_slug, name=name)
    if region:
        workspace.region = region
    session.add(workspace)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        if "workspaces" in str(exc.orig) and "slug" in str(exc.orig):
            raise WorkspaceSlugConflictError(resolved_slug) from exc
        raise

    session.add(Membership(workspace_id=workspace.id, user_id=user_id, role=Role.OWNER))
    session.add(
        WorkspaceCapability(
            workspace_id=workspace.id,
            autonomy_level=AutonomyLevel.MANUAL,
            features_json={},
        )
    )
    await session.flush()
    await write_audit(
        session,
        workspace_id=workspace.id,
        user_id=str(user_id),
        action="workspace.created",
        resource_type="workspace",
        resource_id=workspace.id,
        metadata={"slug": workspace.slug, "name": workspace.name},
    )
    return WorkspaceCreateResult(
        workspace=workspace,
        ws_event="workspace.created",
        ws_payload={
            "workspaceId": workspace.id,
            "slug": workspace.slug,
            "name": workspace.name,
        },
    )


class WorkspaceService:
    def __init__(
        self,
        ctx: TenantContext,
        repo: WorkspaceRepo,
        member_repo: WorkspaceMembershipRepo,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._member_repo = member_repo
        self._session = repo.session

    # -- 读取 ---------------------------------------------------------------

    async def list_for_user(self) -> list[WorkspaceOut]:
        rows = await self._repo.list_for_user(uuid.UUID(self._ctx.user_id))
        return [WorkspaceOut.model_validate(r) for r in rows]

    async def get_by_id_for_user(self, workspace_id: str) -> WorkspaceOut | None:
        rows = await self._repo.list_for_user(uuid.UUID(self._ctx.user_id))
        for r in rows:
            if r.id == workspace_id:
                return WorkspaceOut.model_validate(r)
        return None

    # -- 内部辅助 ----------------------------------------------------

    async def _load_active(self, workspace_id: str) -> Workspace | None:
        row = await self._repo.get_by_id(workspace_id)
        if row is None or row.deleted_at is not None:
            return None
        return row

    def _require_admin(self) -> None:
        if self._ctx.role not in _ADMIN_OR_OWNER:
            raise WorkspaceServiceError(
                "ADMIN or OWNER required",
                details={"role": self._ctx.role.value},
            )

    def _require_owner(self) -> None:
        if self._ctx.role is not Role.OWNER:
            raise WorkspaceServiceError("OWNER required", details={"role": self._ctx.role.value})

    # -- PATCH /workspaces/:id ----------------------------------------------

    async def update_settings(
        self,
        workspace_id: str,
        *,
        name: str | None,
        description: str | None,
        mcp_routing_overrides: dict[str, str] | None,
    ) -> WorkspaceWriteResult | None:
        """应用「常规」标签的补丁。未知 / 已软删除工作区返回 ``None``。

                每个字段都要求 ADMIN+。``description`` 以小型邻接关系存放在
                ``mcp_routing_overrides`` JSON 上，因为 ``workspaces`` 表
                目前没有专用列——这样迁移足迹为零，而文档从同一个
                JSON 映射读取 ``workspace.description``。（前端 M1d-28 忽略任何
                它不认识的字符串键。）
        """
        self._require_admin()
        ws = await self._load_active(workspace_id)
        if ws is None:
            return None

        changed: list[str] = []
        if name is not None and ws.name != name:
            ws.name = name
            changed.append("name")
        if mcp_routing_overrides is not None and dict(ws.mcp_routing_overrides) != dict(
            mcp_routing_overrides
        ):
            ws.mcp_routing_overrides = dict(mcp_routing_overrides)
            changed.append("mcp_routing_overrides")
        if description is not None:
            overrides = dict(ws.mcp_routing_overrides)
            current_meta_raw: Any = overrides.get("_meta")
            current_meta: dict[str, Any] = (
                dict(current_meta_raw) if isinstance(current_meta_raw, dict) else {}
            )
            if current_meta.get("description") != description:
                current_meta["description"] = description
                overrides["_meta"] = current_meta
                ws.mcp_routing_overrides = overrides
                changed.append("description")

        await self._session.flush()
        await write_audit(
            self._session,
            workspace_id=workspace_id,
            user_id=self._ctx.user_id,
            action="workspace.updated",
            resource_type="workspace",
            resource_id=workspace_id,
            metadata={"fields": changed},
        )
        return WorkspaceWriteResult(
            workspace=ws,
            ws_event="workspace.updated",
            ws_payload={
                "workspaceId": workspace_id,
                "fields": changed,
                "by": self._ctx.user_id,
            },
        )

    # -- POST /workspaces/:id/members ---------------------------------------

    async def invite_member(
        self, workspace_id: str, *, email: str, role: Role
    ) -> MemberWriteResult | None:
        """添加成员关系；账号尚不存在时创建占位用户。"""
        self._require_admin()
        ws = await self._load_active(workspace_id)
        if ws is None:
            return None
        if role is Role.OWNER and self._ctx.role is not Role.OWNER:
            raise OwnerGrantRequiresOwnerError(
                "Only an OWNER can grant the OWNER role",
                details={"role": role.value},
            )

        user = await self._member_repo.find_user_by_email(email)
        if user is None:
            user = await create_placeholder_user(self._session, email=email)

        existing = await self._member_repo.get(workspace_id, user.id)
        if existing is not None:
            raise MemberAlreadyExistsError(
                "user is already a member of this workspace",
                details={"userId": str(user.id)},
            )

        membership = await self._member_repo.add(
            workspace_id=workspace_id, user_id=user.id, role=role
        )
        await write_audit(
            self._session,
            workspace_id=workspace_id,
            user_id=self._ctx.user_id,
            action="workspace.member.added",
            resource_type="membership",
            resource_id=membership.id,
            metadata={"email": email, "role": role.value, "userId": str(user.id)},
        )
        return MemberWriteResult(
            member_id=user.id,
            email=user.email,
            role=role,
            ws_event="workspace.member.added",
            ws_payload={
                "workspaceId": workspace_id,
                "userId": str(user.id),
                "email": user.email,
                "role": role.value,
                "by": self._ctx.user_id,
            },
        )

    # -- PATCH /workspaces/:id/members/:user_id -----------------------------

    async def change_member_role(
        self, workspace_id: str, user_id: uuid.UUID, *, role: Role
    ) -> MemberWriteResult | None:
        self._require_admin()
        ws = await self._load_active(workspace_id)
        if ws is None:
            return None
        if role is Role.OWNER and self._ctx.role is not Role.OWNER:
            raise OwnerGrantRequiresOwnerError(
                "Only an OWNER can grant the OWNER role",
                details={"role": role.value},
            )

        membership = await self._member_repo.get(workspace_id, user_id)
        if membership is None:
            return None
        previous = membership.role
        if previous is Role.OWNER and self._ctx.role is not Role.OWNER:
            raise OwnerGrantRequiresOwnerError(
                "Only an OWNER can change an OWNER's role",
                details={"role": self._ctx.role.value},
            )
        if previous is Role.OWNER and role is not Role.OWNER:
            owners = await self._member_repo.count_owners(workspace_id)
            if owners <= 1:
                raise SoleOwnerProtectedError(
                    "cannot demote the sole remaining OWNER",
                    details={"userId": str(user_id)},
                )

        await self._member_repo.change_role(membership, role)
        await write_audit(
            self._session,
            workspace_id=workspace_id,
            user_id=self._ctx.user_id,
            action="workspace.member.role_changed",
            resource_type="membership",
            resource_id=membership.id,
            metadata={"userId": str(user_id), "from": previous.value, "to": role.value},
        )
        return MemberWriteResult(
            member_id=user_id,
            email=membership.user.email,
            role=role,
            ws_event="workspace.member.role_changed",
            ws_payload={
                "workspaceId": workspace_id,
                "userId": str(user_id),
                "from": previous.value,
                "to": role.value,
                "by": self._ctx.user_id,
            },
        )

    # -- DELETE /workspaces/:id/members/:user_id ----------------------------

    async def remove_member(
        self, workspace_id: str, user_id: uuid.UUID
    ) -> MemberWriteResult | None:
        is_self = str(user_id) == str(self._ctx.user_id)
        if not is_self:
            self._require_admin()
        ws = await self._load_active(workspace_id)
        if ws is None:
            return None

        membership: Membership | None = await self._member_repo.get(workspace_id, user_id)
        if membership is None:
            return None
        if not is_self and membership.role is Role.OWNER and self._ctx.role is not Role.OWNER:
            raise OwnerGrantRequiresOwnerError(
                "Only an OWNER can remove another OWNER",
                details={"role": self._ctx.role.value},
            )
        if membership.role is Role.OWNER:
            owners = await self._member_repo.count_owners(workspace_id)
            if owners <= 1:
                raise SoleOwnerProtectedError(
                    "cannot remove the sole remaining OWNER",
                    details={"userId": str(user_id)},
                )
        email = membership.user.email
        previous = membership.role
        await self._member_repo.delete(membership)
        await write_audit(
            self._session,
            workspace_id=workspace_id,
            user_id=self._ctx.user_id,
            action="workspace.member.removed",
            resource_type="membership",
            resource_id=str(user_id),
            metadata={
                "userId": str(user_id),
                "role": previous.value,
                "email": email,
                "is_self": is_self,
                "workspaceName": ws.name,
            },
        )
        return MemberWriteResult(
            member_id=user_id,
            email=email,
            role=previous,
            ws_event="workspace.member.removed",
            ws_payload={
                "workspaceId": workspace_id,
                "workspaceName": ws.name,
                "userId": str(user_id),
                "role": previous.value,
                "by": self._ctx.user_id,
                "is_self": is_self,
            },
        )

    # -- DELETE /workspaces/:id ---------------------------------------------

    async def initiate_delete(
        self, workspace_id: str, *, confirm_slug: str
    ) -> WorkspaceDeleteResult | None:
        """墓碑化工作区；由调用方入队清理 ARQ 任务。"""
        self._require_owner()
        ws = await self._load_active(workspace_id)
        if ws is None:
            return None
        if confirm_slug != ws.slug:
            raise ConfirmSlugMismatchError(
                "confirm_slug does not match the workspace slug",
                details={"workspaceId": workspace_id},
            )
        await self._repo.mark_deleted(workspace_id)
        await write_audit(
            self._session,
            workspace_id=workspace_id,
            user_id=self._ctx.user_id,
            action="workspace.delete_initiated",
            resource_type="workspace",
            resource_id=workspace_id,
            metadata={"slug": ws.slug},
        )
        return WorkspaceDeleteResult(
            workspace_id=workspace_id,
            ws_event="workspace.delete_initiated",
            ws_payload={
                "workspaceId": workspace_id,
                "slug": ws.slug,
                "by": self._ctx.user_id,
            },
        )
