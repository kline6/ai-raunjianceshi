"""收件箱读取端点——聚合的工作区通知。

收件箱界面（M1b）以卡片形式列出：门禁失败、手动执行失败、MCP
健康抖动、不稳定用例升级，以及代理生成 / 诊断事件。

``WORKSPACE_INVITE``（M1e-9）是第一个真实的、非桩的类别：发给
调用方邮箱的待处理邀请，在此呈现，使已注册用户可以在应用内
批准 / 拒绝，而不必去翻邀请邮件。由于收件人（按定义）还不是
目标工作区的成员，本端点只要求已认证会话，
而不要求是某个特定工作区的成员——这与它渲染所在的 ``_app``
外壳的其余部分不同。

``DEPLOY_GATE_FAIL``、``MANUAL_RUN_FAIL``、``MCP_HEALTH`` 与
``FLAKY_PROMOTION``（M1e-9 的后续）现在也是真实的，作用域限定到
调用方的**当前**工作区（``X-Workspace-Id``，仅当调用方确实是成员时才解析——
见 ``_member_workspace_id``）。``AGENT_GENERATION``
与 ``AGENT_DIAGNOSIS`` 仍是仅约定线路形状的桩，等待 M1d/M2 的代理
事件聚合器。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.invitation import Invitation
from divine_db.models.mcp_provider import McpProvider
from divine_db.models.run import Run
from divine_db.models.user import User
from divine_db.repositories.defects import DefectRepo
from divine_db.repositories.mcp_providers import McpProviderRepo
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.requirements import RequirementRepo
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_db.repositories.workspace_members import WorkspaceMembershipRepo
from divine_shared.domain.enums import Role, RunTrigger

from divine_api.auth.db import get_async_session
from divine_api.auth.manager import current_active_user
from divine_api.deps.scope import TenantContext
from divine_api.services.analytics_service import AnalyticsService
from divine_api.services.invitation_service import InvitationService
from divine_api.settings import get_settings

router = APIRouter(prefix="/api/v1", tags=["inbox"])


InboxKind = Literal[
    "DEPLOY_GATE_FAIL",
    "MANUAL_RUN_FAIL",
    "MCP_HEALTH",
    "FLAKY_PROMOTION",
    "AGENT_GENERATION",
    "AGENT_DIAGNOSIS",
    "WORKSPACE_INVITE",
]

# CI 触发的执行会门禁发布；MANUAL 执行是人手动点「立即执行」。
_GATE_TRIGGERS = (RunTrigger.WEBHOOK, RunTrigger.CI_PUSH, RunTrigger.CI_PR)
_MANUAL_TRIGGERS = (RunTrigger.MANUAL,)
_MAX_CARDS_PER_AGGREGATOR = 10


class InboxItem(BaseModel):
    """收件箱流中的一张通知卡片。"""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    kind: InboxKind
    title: str
    body: str
    created_at: str = Field(alias="createdAt")
    # 可选的回链展示 id（例如某次执行 / 缺陷的公开 id），供需要的
    # 类别使用。WORKSPACE_INVITE 没有天然引用——标题里已经
    # 写明了工作区。
    ref: str | None = None
    status: Literal["unread", "read", "dismissed"] = "unread"
    # 目前只有 WORKSPACE_INVITE 会设置它——卡片上的倒计时徽标。
    expires_at: str | None = Field(default=None, alias="expiresAt")


class InboxResponse(BaseModel):
    """``GET /inbox`` 的响应外壳——条目列表 + 未读徽标计数。"""

    model_config = ConfigDict(populate_by_name=True)

    items: list[InboxItem] = Field(default_factory=list)
    unread_count: int = Field(default=0, alias="unreadCount")


def _invite_card(invitation: Invitation) -> InboxItem:
    who = invitation.creator.name if invitation.creator else "Someone"
    return InboxItem(
        id=invitation.id,
        kind="WORKSPACE_INVITE",
        title=f"{who} invited you to {invitation.workspace.name}",
        body=f"Join as {invitation.role.value.title()} — approve or decline below.",
        created_at=invitation.created_at.isoformat(),
        expires_at=invitation.expires_at.isoformat(),
        ref=str(invitation.workspace_id),
    )


def _run_card(run: Run, *, kind: Literal["DEPLOY_GATE_FAIL", "MANUAL_RUN_FAIL"]) -> InboxItem:
    when = run.completed_at or run.created_at
    if kind == "DEPLOY_GATE_FAIL":
        title = f"Gate failed: {run.name}"
        body = f"{run.env} · {run.trigger.value.lower()} trigger · {run.status.value}"
    else:
        title = f"Run failed: {run.name}"
        body = f"{run.env} · manual run · {run.status.value}"
    return InboxItem(
        id=f"run:{run.id}",
        kind=kind,
        title=title,
        body=body,
        ref=run.public_id,
        created_at=when.isoformat(),
    )


def _mcp_health_card(provider: McpProvider) -> InboxItem:
    when = provider.last_health_at or provider.updated_at
    return InboxItem(
        id=f"mcp:{provider.id}",
        kind="MCP_HEALTH",
        title=f"{provider.name} is unreachable",
        body="Last health check reported 'down' — verify the endpoint and credentials.",
        created_at=when.isoformat(),
        ref=provider.name,
    )


async def _member_workspace_id(
    session: AsyncSession, user: User, x_workspace_id: str | None
) -> str | None:
    """把 ``X-Workspace-Id`` 解析为调用方确实所属的工作区，
    或 ``None``。与 ``require_workspace_membership`` 不同，这里会
    静默降级而不是 400/403：``/inbox`` 必须对零工作区的新用户
    继续可用（他只有一张 WORKSPACE_INVITE 卡片可看），
    面对外来的 / 过期的请求头时，我们只是省略工作区作用域的
    卡片，而不是让整个信息流失败。
    """
    if not x_workspace_id:
        return None
    membership = await WorkspaceMembershipRepo(session).get(x_workspace_id, user.id)
    return x_workspace_id if membership is not None else None


async def _gate_and_run_cards(session: AsyncSession, workspace_id: str) -> list[InboxItem]:
    run_repo = RunRepo(session)
    gate_runs = await run_repo.list_failed_by_workspace(
        workspace_id, triggers=_GATE_TRIGGERS, limit=_MAX_CARDS_PER_AGGREGATOR
    )
    manual_runs = await run_repo.list_failed_by_workspace(
        workspace_id, triggers=_MANUAL_TRIGGERS, limit=_MAX_CARDS_PER_AGGREGATOR
    )
    return [_run_card(run, kind="DEPLOY_GATE_FAIL") for run in gate_runs] + [
        _run_card(run, kind="MANUAL_RUN_FAIL") for run in manual_runs
    ]


async def _mcp_health_cards(session: AsyncSession, workspace_id: str) -> list[InboxItem]:
    providers = await McpProviderRepo(session).list_unhealthy_by_workspace(
        workspace_id, limit=_MAX_CARDS_PER_AGGREGATOR
    )
    return [_mcp_health_card(provider) for provider in providers]


async def _flaky_cards(session: AsyncSession, workspace_id: str, user: User) -> list[InboxItem]:
    """``FLAKY_PROMOTION`` 卡片。

    注意：并不存在持久化的「刚刚变得不稳定」事件可以支撑真正的
    「升级」判定。这里复用既有的 M1-26 规则
    （:meth:`AnalyticsService.flaky`：某用例在最近参与的 10 次执行中
    总体方差 > 0.2，且样本数 >= 3），并在每次
    调用时重新计算。这些卡片表示「当前不稳定」，而不是「刚刚被标记」——
    卡片的时间戳是查询时刻，而不是升级时刻。
    """
    ctx = TenantContext(workspace_id=workspace_id, user_id=str(user.id), role=Role.VIEWER)
    analytics = AnalyticsService(
        ctx,
        RunRepo(session),
        ProjectRepo(session),
        RequirementRepo(session),
        TestCaseRepo(session),
        DefectRepo(session),
    )
    projects = await ProjectRepo(session).list_by_workspace(workspace_id)
    now = datetime.now(UTC).isoformat()
    cards: list[InboxItem] = []
    for project in projects:
        for case in await analytics.flaky(project.id) or []:
            cards.append(
                InboxItem(
                    id=f"flaky:{project.id}:{case.case_id}",
                    kind="FLAKY_PROMOTION",
                    title=f"{case.public_id} looks flaky in {project.name}",
                    body=(
                        f"Flake rate {case.flake_rate:.0%} over the last "
                        f"{case.sample_size} runs it appeared in."
                    ),
                    created_at=now,
                    ref=case.public_id,
                )
            )
    return cards


@router.get("/inbox", response_model=InboxResponse)
async def list_inbox(
    user: User = Depends(current_active_user),
    status_filter: str = Query(default="all", alias="status"),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    session: AsyncSession = Depends(get_async_session),
) -> InboxResponse:
    """列出调用方的收件箱条目。

    ``WORKSPACE_INVITE`` 是跨工作区的（按调用方邮箱）；另外四个
    工作区作用域的聚合器仅在 ``X-Workspace-Id`` 解析到
    调用方所属的工作区时才运行。``AGENT_GENERATION``/
    ``AGENT_DIAGNOSIS`` 保持为空（尚无聚合器）。
    """
    _ = status_filter
    settings = get_settings()
    invitation_service = InvitationService(
        session, web_url=settings.web_url, ttl_hours=settings.invite_ttl_hours
    )
    items = [_invite_card(inv) for inv in await invitation_service.list_my_invitations(actor=user)]

    workspace_id = await _member_workspace_id(session, user, x_workspace_id)
    if workspace_id is not None:
        items += await _gate_and_run_cards(session, workspace_id)
        items += await _mcp_health_cards(session, workspace_id)
        items += await _flaky_cards(session, workspace_id, user)

    items.sort(key=lambda item: item.created_at, reverse=True)
    return InboxResponse(items=items, unread_count=len(items))
