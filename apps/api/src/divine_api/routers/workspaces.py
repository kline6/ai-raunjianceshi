"""工作区读取 + M1d-28 设置/成员/危险区端点（docs/API.md §3.1）。

``GET /workspaces`` 按用户限定作用域（只列出调用者是成员的工作区）。
详情 + 成员路由就地校验成员身份，对非成员返回 **403**
（工作区存在，但对调用者不可见）。

M1d-28 写入接口面——:func:`update_workspace`、:func:`invite_workspace_member`、
:func:`change_workspace_member_role`、:func:`remove_workspace_member`、
:func:`delete_workspace`——共用同一个 workspace-id 路径参数。它们
就地针对请求用户解析成员身份 + 角色（因为路径
键是 ``workspace_id`` 而不是 ``workspaceId``，通用的 ``TenantContext``
依赖无法直接取到它，除非绕一圈路径名）。

``DELETE /workspaces/:id`` 处理器入队一个占位的
``workspace_cleanup`` ARQ 任务；runner 侧执行器目前是桩（见
``apps/runner/.../jobs/workspace_cleanup.py``），将在 M2+ 落地。工作区
行通过 ``deleted_at`` 打墓碑，因此即使清理任务仍在排队，
列表/详情读取也会短路。
"""

from __future__ import annotations

import uuid
from typing import Any

from arq.connections import ArqRedis
from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.user import User
from divine_db.repositories.workspace_members import WorkspaceMembershipRepo
from divine_db.repositories.workspaces import WorkspaceRepo
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.auth.manager import current_active_user
from divine_api.deps.arq import get_arq
from divine_api.deps.scope import TenantContext
from divine_api.schemas.workspace import (
    WorkspaceCreate,
    WorkspaceDeleteAccepted,
    WorkspaceDeleteConfirm,
    WorkspaceDetail,
    WorkspaceExportAccepted,
    WorkspaceExportStatus,
    WorkspaceMemberInvite,
    WorkspaceMemberPublic,
    WorkspaceMemberRoleUpdate,
    WorkspacePublic,
    WorkspaceUpdate,
)
from divine_api.services.workspace_service import (
    ConfirmSlugMismatchError,
    MemberAlreadyExistsError,
    OwnerGrantRequiresOwnerError,
    SoleOwnerProtectedError,
    WorkspaceService,
    WorkspaceServiceError,
    WorkspaceSlugConflictError,
    create_workspace_for_user,
)
from divine_api.ws.publisher import publish_event

router = APIRouter(prefix="/api/v1", tags=["workspaces"])

# ``workspace_cleanup`` 作为共享队列 ``divine:runs`` 上的附加 ARQ 函数
# 发布（今天只有单个 worker 进程；见
# ``apps/runner/.../worker.py`` 的 ``WorkerSettings.functions``）。未来拆到
# 独立低优先级队列的前提是清理执行器的 TODO 先落地。
_CLEANUP_QUEUE = "divine:runs"


def _error_envelope(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    """按 docs/API.md §3 规定的规范 ``{"error": {...}}`` 载荷。"""
    return {"error": {"code": code, "message": message, "details": details}}


async def _membership_or_403(repo: WorkspaceRepo, *, workspace_id: str, user: User) -> None:
    """当 ``user`` 不是 ``workspace_id`` 的成员时抛 403。"""
    memberships = await repo.list_memberships_for_user(user.id)
    if not any(m.workspace_id == workspace_id for m in memberships):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="user is not a member of the requested workspace",
        )


async def _resolve_role(
    member_repo: WorkspaceMembershipRepo, *, workspace_id: str, user: User
) -> Role:
    """返回调用者在 ``workspace_id`` 中的角色，否则抛 403。"""
    membership = await member_repo.get(workspace_id, user.id)
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="user is not a member of the requested workspace",
        )
    return membership.role


def _build_service(
    session: AsyncSession, *, workspace_id: str, user_id: str, role: Role
) -> WorkspaceService:
    ctx = TenantContext(workspace_id=workspace_id, user_id=user_id, role=role)
    repo = WorkspaceRepo(session)
    member_repo = WorkspaceMembershipRepo(session)
    return WorkspaceService(ctx, repo, member_repo)


def _detail_from(ws: object) -> WorkspaceDetail:
    """校验 ORM 行，并把 JSON 内的 description 提升回响应。"""
    detail = WorkspaceDetail.model_validate(ws)
    overrides = detail.mcp_routing_overrides or {}
    meta = overrides.get("_meta")
    if isinstance(meta, dict):
        description = meta.get("description")
        if isinstance(description, str):
            detail = detail.model_copy(update={"description": description})
    return detail


@router.get("/workspaces", response_model=list[WorkspacePublic])
async def list_workspaces(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> list[WorkspacePublic]:
    """列出当前用户所属（且有效）的工作区。"""
    rows = await WorkspaceRepo(session).list_for_user(user.id)
    return [WorkspacePublic.model_validate(r) for r in rows]


@router.post(
    "/workspaces",
    response_model=WorkspacePublic,
    status_code=status.HTTP_201_CREATED,
)
async def create_workspace(
    body: WorkspaceCreate,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspacePublic:
    """创建工作区；调用者成为其 OWNER，且无需 LLM 就绪。

    不做成员/角色门禁——一个还没有任何工作区的用户必须能建出
    他的第一个（吃狗粮阻塞项 #1）。Slug 冲突返回 409
    ``DUPLICATE_WORKSPACE_SLUG``。
    """
    try:
        outcome = await create_workspace_for_user(
            session,
            user_id=user.id,
            name=body.name,
            slug=body.slug,
            region=body.region,
        )
    except WorkspaceSlugConflictError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_409_CONFLICT)
    await session.commit()
    await session.refresh(outcome.workspace)
    public = WorkspacePublic.model_validate(outcome.workspace)
    await publish_event(
        request,
        topic=f"workspace:{outcome.workspace.id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return public


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceDetail)
async def get_workspace(
    workspace_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspaceDetail:
    """返回单个工作区；调用者非成员时 403。"""
    repo = WorkspaceRepo(session)
    await _membership_or_403(repo, workspace_id=workspace_id, user=user)
    row = await repo.get_by_id(workspace_id)
    if row is None or row.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="workspace not found")
    return _detail_from(row)


@router.get("/workspaces/{workspace_id}/members", response_model=list[WorkspaceMemberPublic])
async def list_workspace_members(
    workspace_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> list[WorkspaceMemberPublic]:
    """列出工作区的全部成员；调用者非成员时 403。"""
    repo = WorkspaceRepo(session)
    await _membership_or_403(repo, workspace_id=workspace_id, user=user)
    members = await repo.list_members(workspace_id)
    return [
        WorkspaceMemberPublic(
            user_id=m.user.id,
            email=m.user.email,
            name=m.user.name,
            role=m.role,
            joined_at=m.created_at,
        )
        for m in members
        if m.user is not None
    ]


# ---------------------------------------------------------------------------
# M1d-28 写入端点
# ---------------------------------------------------------------------------


def _raise_service_error(exc: WorkspaceServiceError, *, status_code: int) -> None:
    raise HTTPException(
        status_code=status_code,
        detail=_error_envelope(exc.code, exc.message, exc.details),
    )


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceDetail)
async def update_workspace(
    workspace_id: str,
    request: Request,
    raw_body: dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspaceDetail:
    """修补 General 标签页字段。要求 ADMIN+；``slug`` 不可变。"""
    if "slug" in raw_body:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_error_envelope(
                "IMMUTABLE_SLUG",
                "workspace slug cannot be changed",
                {"workspaceId": workspace_id},
            ),
        )
    try:
        body = WorkspaceUpdate.model_validate(raw_body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_error_envelope(
                "VALIDATION_ERROR", "invalid request body", {"errors": exc.errors()}
            ),
        ) from exc

    member_repo = WorkspaceMembershipRepo(session)
    role = await _resolve_role(member_repo, workspace_id=workspace_id, user=user)
    svc = _build_service(session, workspace_id=workspace_id, user_id=str(user.id), role=role)
    try:
        outcome = await svc.update_settings(
            workspace_id,
            name=body.name,
            description=body.description,
            mcp_routing_overrides=body.mcp_routing_overrides,
        )
    except WorkspaceServiceError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_403_FORBIDDEN)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="workspace not found")
    await session.commit()
    await session.refresh(outcome.workspace)
    detail = _detail_from(outcome.workspace)
    if body.description is not None:
        detail = detail.model_copy(update={"description": body.description})
    await publish_event(
        request,
        topic=f"workspace:{workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@router.post(
    "/workspaces/{workspace_id}/members",
    response_model=WorkspaceMemberPublic,
    status_code=status.HTTP_201_CREATED,
)
async def invite_workspace_member(
    workspace_id: str,
    body: WorkspaceMemberInvite,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspaceMemberPublic:
    """按邮箱 + 角色添加成员。要求 OWNER/ADMIN；授予 OWNER 仅限 OWNER。"""
    member_repo = WorkspaceMembershipRepo(session)
    role = await _resolve_role(member_repo, workspace_id=workspace_id, user=user)
    svc = _build_service(session, workspace_id=workspace_id, user_id=str(user.id), role=role)
    try:
        outcome = await svc.invite_member(workspace_id, email=body.email, role=body.role)
    except OwnerGrantRequiresOwnerError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_403_FORBIDDEN)
    except MemberAlreadyExistsError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_409_CONFLICT)
    except WorkspaceServiceError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_403_FORBIDDEN)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="workspace not found")
    await session.commit()
    # 重新加载成员行，以便返回规范的 joined_at + 名称
    # （占位用户路径会新建一行，服务层辅助函数已刷新过；
    # 此处再加载一次可保持响应形状统一）。
    reloaded = await member_repo.get(workspace_id, outcome.member_id)
    if reloaded is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="membership missing"
        )
    await publish_event(
        request,
        topic=f"workspace:{workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return WorkspaceMemberPublic(
        user_id=reloaded.user.id,
        email=reloaded.user.email,
        name=reloaded.user.name,
        role=reloaded.role,
        joined_at=reloaded.created_at,
    )


@router.patch(
    "/workspaces/{workspace_id}/members/{user_id}",
    response_model=WorkspaceMemberPublic,
)
async def change_workspace_member_role(
    workspace_id: str,
    user_id: uuid.UUID,
    body: WorkspaceMemberRoleUpdate,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspaceMemberPublic:
    """修改某个成员的角色。要求 OWNER/ADMIN；授予 OWNER 仅限 OWNER。"""
    member_repo = WorkspaceMembershipRepo(session)
    role = await _resolve_role(member_repo, workspace_id=workspace_id, user=user)
    svc = _build_service(session, workspace_id=workspace_id, user_id=str(user.id), role=role)
    try:
        outcome = await svc.change_member_role(workspace_id, user_id, role=body.role)
    except OwnerGrantRequiresOwnerError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_403_FORBIDDEN)
    except SoleOwnerProtectedError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_400_BAD_REQUEST)
    except WorkspaceServiceError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_403_FORBIDDEN)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="member not found")
    await session.commit()
    reloaded = await member_repo.get(workspace_id, user_id)
    if reloaded is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="membership missing"
        )
    await publish_event(
        request,
        topic=f"workspace:{workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return WorkspaceMemberPublic(
        user_id=reloaded.user.id,
        email=reloaded.user.email,
        name=reloaded.user.name,
        role=reloaded.role,
        joined_at=reloaded.created_at,
    )


@router.delete(
    "/workspaces/{workspace_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_workspace_member(
    workspace_id: str,
    user_id: uuid.UUID,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """移除成员。允许自我移除，唯一 OWNER 除外。"""
    member_repo = WorkspaceMembershipRepo(session)
    role = await _resolve_role(member_repo, workspace_id=workspace_id, user=user)
    svc = _build_service(session, workspace_id=workspace_id, user_id=str(user.id), role=role)
    try:
        outcome = await svc.remove_member(workspace_id, user_id)
    except OwnerGrantRequiresOwnerError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_403_FORBIDDEN)
    except SoleOwnerProtectedError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_400_BAD_REQUEST)
    except WorkspaceServiceError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_403_FORBIDDEN)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="member not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/workspaces/{workspace_id}",
    response_model=WorkspaceDeleteAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_workspace(
    workspace_id: str,
    body: WorkspaceDeleteConfirm,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis = Depends(get_arq),
) -> WorkspaceDeleteAccepted:
    """仅限 OWNER、需输入 slug 确认的删除。立即打墓碑，异步清理。"""
    member_repo = WorkspaceMembershipRepo(session)
    role = await _resolve_role(member_repo, workspace_id=workspace_id, user=user)
    svc = _build_service(session, workspace_id=workspace_id, user_id=str(user.id), role=role)
    try:
        outcome = await svc.initiate_delete(workspace_id, confirm_slug=body.confirm_slug)
    except ConfirmSlugMismatchError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_400_BAD_REQUEST)
    except WorkspaceServiceError as exc:
        await session.rollback()
        _raise_service_error(exc, status_code=status.HTTP_403_FORBIDDEN)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="workspace not found")

    job = await arq.enqueue_job("workspace_cleanup", workspace_id, _queue_name=_CLEANUP_QUEUE)
    cleanup_job_id = job.job_id if job is not None else f"local-{workspace_id}"
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{workspace_id}",
        event=outcome.ws_event,
        data={**outcome.ws_payload, "cleanupJobId": cleanup_job_id},
    )
    return WorkspaceDeleteAccepted(cleanup_job_id=cleanup_job_id)


# M4-29 工作区导出。仅限 OWNER/ADMIN——归档包含所有实体
# （密钥已脱敏），因此不能让查看者/成员导出。
_EXPORT_ROLES: set[Role] = {Role.OWNER, Role.ADMIN}
_EXPORT_QUEUE = "divine:runs"


@router.post(
    "/workspaces/{workspace_id}/export",
    response_model=WorkspaceExportAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def export_workspace(
    workspace_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis = Depends(get_arq),
) -> WorkspaceExportAccepted:
    """入队组装一个可移植的工作区归档（M4-29）。OWNER/ADMIN。"""
    from divine_db.ids import new_id

    member_repo = WorkspaceMembershipRepo(session)
    role = await _resolve_role(member_repo, workspace_id=workspace_id, user=user)
    if role not in _EXPORT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="workspace export requires OWNER or ADMIN",
        )
    export_id = new_id()
    job = await arq.enqueue_job(
        "export_workspace", workspace_id, export_id, _queue_name=_EXPORT_QUEUE
    )
    return WorkspaceExportAccepted(export_job_id=job.job_id if job is not None else export_id)


@router.get(
    "/workspaces/{workspace_id}/export/{job_id}",
    response_model=WorkspaceExportStatus,
)
async def get_workspace_export(
    workspace_id: str,
    job_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis = Depends(get_arq),
) -> WorkspaceExportStatus:
    """轮询导出任务；就绪时给出 24 小时有效的预签名下载 URL。"""
    from arq.jobs import Job as ArqJob

    member_repo = WorkspaceMembershipRepo(session)
    role = await _resolve_role(member_repo, workspace_id=workspace_id, user=user)
    if role not in _EXPORT_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="workspace export requires OWNER or ADMIN",
        )
    job = ArqJob(job_id, arq, _queue_name=_EXPORT_QUEUE)
    job_status = await job.status()
    if job_status in {"complete", "Complete"} or str(job_status) == "JobStatus.complete":
        result = await job.result(timeout=1)
        if isinstance(result, dict):
            return WorkspaceExportStatus(
                status=str(result.get("status", "error")),
                download_url=_opt_str(result.get("download_url")),
                size_bytes=_opt_int(result.get("size_bytes")),
                error=_opt_str(result.get("error")),
            )
        return WorkspaceExportStatus(status="error", error="malformed job result")
    if str(job_status) in {"JobStatus.not_found", "not_found"}:
        return WorkspaceExportStatus(status="not_found")
    return WorkspaceExportStatus(status="in_progress")


@router.post(
    "/workspaces/import",
    response_model=WorkspaceDetail,
    status_code=status.HTTP_201_CREATED,
)
async def import_workspace(
    request: Request,
    file: UploadFile = File(description="workspace-*.tar.gz 导出归档。"),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> WorkspaceDetail:
    """从导出归档恢复/克隆一个工作区（M4-30）。

    从归档的结构性测试资产（项目/测试集/用例/步骤/需求）创建一个
    归调用者所有的新工作区。密钥**不**在归档中，
    必须手工重新录入。schema 版本不匹配 → 400。
    """
    from divine_api.services.workspace_import_service import (
        WorkspaceImportError,
        WorkspaceImportService,
    )

    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="empty upload")
    svc = WorkspaceImportService(session, user_id=str(user.id))
    try:
        workspace = await svc.import_archive(raw)
    except WorkspaceImportError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{workspace.id}",
        event="workspace.imported",
        data={"workspaceId": workspace.id, "name": workspace.name},
    )
    return WorkspaceDetail.model_validate(workspace, from_attributes=True)


def _opt_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _opt_int(value: object) -> int | None:
    return value if isinstance(value, int) else None
