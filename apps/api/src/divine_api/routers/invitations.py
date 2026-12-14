"""M1e 邀请路由。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.user import User
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.auth.manager import auth_backend, current_active_user, get_jwt_strategy
from divine_api.services.invitation_service import (
    InvitationConflictError,
    InvitationEmailMismatchError,
    InvitationForbiddenError,
    InvitationNotFoundError,
    InvitationService,
)
from divine_api.settings import get_settings
from divine_api.ws.publisher import publish_event

router = APIRouter(prefix="/api/v1", tags=["invitations"])


class InvitationCreateRequest(BaseModel):
    email: EmailStr
    role: Role


class InvitationOut(BaseModel):
    id: str
    email: str
    role: Role
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    declined_at: datetime | None
    link: str | None = None


class InvitationListEnvelope(BaseModel):
    items: list[InvitationOut]


class InvitationValidateResponse(BaseModel):
    email: str
    role: Role
    workspace_name: str
    expires_at: datetime


class InvitationLookupResponse(BaseModel):
    """``GET .../invitations/lookup``——只返回是否存在与名称，绝不返回 id 或任何
    其他字段，使邀请编辑器的自动补全无法被用来
    枚举账号（最多只能确认「这个具体邮箱有没有账号」）。
    """

    exists: bool
    name: str | None = None


class AcceptInviteRequest(BaseModel):
    token: str = Field(min_length=1)
    # 被邀请的地址。只有与该邀请匹配时
    # 接受才生效——链接是私人的，不是共享注册链接。
    email: EmailStr
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8)


class AcceptInviteResponse(BaseModel):
    ok: bool = True
    # 当被邀请邮箱已拥有有效账号时为 False：
    # 成员关系已附加，但调用方必须用其
    # 既有凭证登录（不签发会话 cookie）。
    requires_login: bool = False


def _service(session: AsyncSession) -> InvitationService:
    settings = get_settings()
    return InvitationService(
        session,
        web_url=settings.web_url,
        ttl_hours=settings.invite_ttl_hours,
    )


@router.post(
    "/workspaces/{workspace_id}/invitations",
    response_model=InvitationOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_invitation(
    workspace_id: str,
    body: InvitationCreateRequest,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> InvitationOut:
    try:
        outcome = await _service(session).create_invitation(
            workspace_id=workspace_id,
            email=str(body.email),
            role=body.role,
            actor=user,
        )
    except InvitationForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden") from exc
    except InvitationConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="already a member"
        ) from exc
    await session.commit()
    inv = outcome.invitation
    await publish_event(
        request,
        topic=f"workspace:{workspace_id}",
        event="workspace.invitation.created",
        data={
            "workspaceId": workspace_id,
            "invitationId": inv.id,
            "email": inv.email,
            "role": inv.role.value,
        },
    )
    return InvitationOut(
        id=inv.id,
        email=inv.email,
        role=inv.role,
        expires_at=inv.expires_at,
        accepted_at=inv.accepted_at,
        revoked_at=inv.revoked_at,
        declined_at=inv.declined_at,
        link=outcome.link,
    )


@router.get(
    "/workspaces/{workspace_id}/invitations",
    response_model=InvitationListEnvelope,
)
async def list_invitations(
    workspace_id: str,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> InvitationListEnvelope:
    try:
        rows = await _service(session).list_invitations(workspace_id=workspace_id, actor=user)
    except InvitationForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden") from exc
    return InvitationListEnvelope(
        items=[
            InvitationOut(
                id=row.id,
                email=row.email,
                role=row.role,
                expires_at=row.expires_at,
                accepted_at=row.accepted_at,
                revoked_at=row.revoked_at,
                declined_at=row.declined_at,
            )
            for row in rows
        ]
    )


@router.get(
    "/workspaces/{workspace_id}/invitations/lookup",
    response_model=InvitationLookupResponse,
)
async def lookup_invitee(
    workspace_id: str,
    email: str = Query(min_length=3),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> InvitationLookupResponse:
    """``email`` 是否已有注册账号？为邀请编辑器的自动补全确认标签提供数据。
    门禁与创建邀请完全一致（本工作区的 ADMIN/OWNER）——见 ``lookup_user`` 的 docstring。
    """
    try:
        name = await _service(session).lookup_user(
            workspace_id=workspace_id, email=email, actor=user
        )
    except InvitationForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden") from exc
    return InvitationLookupResponse(exists=name is not None, name=name)


@router.get(
    "/invitations/validate",
    response_model=InvitationValidateResponse,
)
async def validate_invitation(
    token: str = Query(min_length=1),
    session: AsyncSession = Depends(get_async_session),
) -> InvitationValidateResponse:
    try:
        inv = await _service(session).validate_token(token)
    except InvitationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="invite not found"
        ) from exc
    return InvitationValidateResponse(
        email=inv.email,
        role=inv.role,
        workspace_name=inv.workspace.name,
        expires_at=inv.expires_at,
    )


@router.post("/invitations/{invitation_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    invitation_id: str,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    try:
        inv = await _service(session).revoke(invitation_id=invitation_id, actor=user)
    except InvitationForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden") from exc
    except InvitationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="invite not found"
        ) from exc
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{inv.workspace_id}",
        event="workspace.invitation.revoked",
        data={
            "workspaceId": inv.workspace_id,
            "invitationId": inv.id,
            "email": inv.email,
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/invitations/{invitation_id}/resend", response_model=InvitationOut)
async def resend_invitation(
    invitation_id: str,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> InvitationOut:
    try:
        outcome = await _service(session).resend(invitation_id=invitation_id, actor=user)
    except InvitationForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden") from exc
    except InvitationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="invite not found"
        ) from exc
    await session.commit()
    inv = outcome.invitation
    await publish_event(
        request,
        topic=f"workspace:{inv.workspace_id}",
        event="workspace.invitation.updated",
        data={
            "workspaceId": inv.workspace_id,
            "invitationId": inv.id,
            "email": inv.email,
            "role": inv.role.value,
        },
    )
    return InvitationOut(
        id=inv.id,
        email=inv.email,
        role=inv.role,
        expires_at=inv.expires_at,
        accepted_at=inv.accepted_at,
        revoked_at=inv.revoked_at,
        declined_at=inv.declined_at,
        link=outcome.link,
    )


class InvitationRoleUpdate(BaseModel):
    role: Role


@router.patch("/invitations/{invitation_id}", response_model=InvitationOut)
async def update_invitation_role(
    invitation_id: str,
    body: InvitationRoleUpdate,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> InvitationOut:
    try:
        inv = await _service(session).update_role(
            invitation_id=invitation_id, role=body.role, actor=user
        )
    except InvitationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="invite not found"
        ) from exc
    except InvitationForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden") from exc
    except InvitationConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc) or "Invitation is no longer pending.",
        ) from exc
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{inv.workspace_id}",
        event="workspace.invitation.updated",
        data={
            "workspaceId": inv.workspace_id,
            "invitationId": inv.id,
            "email": inv.email,
            "role": inv.role.value,
        },
    )
    return InvitationOut(
        id=inv.id,
        email=inv.email,
        role=inv.role,
        expires_at=inv.expires_at,
        accepted_at=inv.accepted_at,
        revoked_at=inv.revoked_at,
        declined_at=inv.declined_at,
        link=None,
    )


@router.post(
    "/auth/accept-invite",
    response_model=AcceptInviteResponse,
)
async def accept_invitation(
    body: AcceptInviteRequest,
    request: Request,
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    try:
        outcome = await _service(session).accept(
            token=body.token,
            email=body.email,
            name=body.name,
            password=body.password,
        )
    except InvitationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="invite not found"
        ) from exc
    except InvitationEmailMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invitation was issued to a different email address.",
        ) from exc
    await session.commit()
    if outcome.invitation is not None:
        ws_id = outcome.invitation.workspace_id
        await publish_event(
            request,
            topic=f"workspace:{ws_id}",
            event="workspace.member.joined",
            data={
                "workspaceId": ws_id,
                "userId": str(outcome.user.id),
                "email": outcome.user.email,
                "role": outcome.invitation.role.value,
            },
        )
        await publish_event(
            request,
            topic=f"workspace:{ws_id}",
            event="workspace.invitation.accepted",
            data={
                "workspaceId": ws_id,
                "invitationId": outcome.invitation.id,
                "email": outcome.invitation.email,
            },
        )
    if not outcome.issues_session:
        # 被邀请邮箱已拥有有效账号。成员关系已
        # 附加，但不签发会话 cookie：被邀请人用
        # 既有凭证登录。绝不通过链接重置该账号。
        return JSONResponse(
            content=AcceptInviteResponse(ok=True, requires_login=True).model_dump(),
            status_code=status.HTTP_200_OK,
        )
    # FastAPI-Users 的 CookieTransport 登录只返回 204，并仅携带
    # Set-Cookie 头。而接受邀请的接口契约返回 JSON 响应体
    # （``AcceptInviteResponse``）**并**设置会话 cookie，因此构造一个 200
    # JSON 响应，再把认证 cookie 嫁接到它上面。
    login_response = await auth_backend.login(get_jwt_strategy(), outcome.user)
    response = JSONResponse(
        content=AcceptInviteResponse(ok=True, requires_login=False).model_dump(),
        status_code=status.HTTP_200_OK,
    )
    for key, value in login_response.raw_headers:
        if key.lower() == b"set-cookie":
            response.raw_headers.append((key, value))
    return response


@router.post("/invitations/{invitation_id}/approve", status_code=status.HTTP_204_NO_CONTENT)
async def approve_invitation(
    invitation_id: str,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """应用内批准：调用方已以被邀请人身份认证，因此
    这里跳过了 ``/auth/accept-invite`` 面对匿名链接点击时所需的
    令牌 / 密码 /「设置你的名称」这些绕行步骤。
    """
    try:
        membership = await _service(session).approve(invitation_id=invitation_id, actor=user)
    except InvitationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="invite not found"
        ) from exc
    except InvitationEmailMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invitation was issued to a different email address.",
        ) from exc
    await session.commit()
    ws_id = membership.workspace_id
    await publish_event(
        request,
        topic=f"workspace:{ws_id}",
        event="invitation.resolved",
        data={"invitationId": invitation_id, "status": "approved", "email": user.email},
    )
    await publish_event(
        request,
        topic=f"workspace:{ws_id}",
        event="workspace.member.joined",
        data={
            "workspaceId": ws_id,
            "userId": str(user.id),
            "email": user.email,
            "role": membership.role.value,
        },
    )
    await publish_event(
        request,
        topic=f"workspace:{ws_id}",
        event="workspace.invitation.accepted",
        data={
            "workspaceId": ws_id,
            "invitationId": invitation_id,
            "email": user.email,
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/invitations/{invitation_id}/decline", status_code=status.HTTP_204_NO_CONTENT)
async def decline_invitation(
    invitation_id: str,
    request: Request,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    try:
        invitation = await _service(session).decline(invitation_id=invitation_id, actor=user)
    except InvitationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="invite not found"
        ) from exc
    except InvitationEmailMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invitation was issued to a different email address.",
        ) from exc
    await session.commit()
    ws_id = invitation.workspace_id
    await publish_event(
        request,
        topic=f"workspace:{ws_id}",
        event="invitation.resolved",
        data={"invitationId": invitation_id, "status": "declined", "email": invitation.email},
    )
    await publish_event(
        request,
        topic=f"workspace:{ws_id}",
        event="workspace.invitation.updated",
        data={
            "workspaceId": ws_id,
            "invitationId": invitation_id,
            "email": user.email,
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
