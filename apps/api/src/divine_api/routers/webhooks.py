"""入站 webhook 接收端点——``/api/v1/webhooks`` 下按服务商区分的端点。

M1d-16 交付 GitHub 处理器，M1d-17 交付 GitLab 处理器，M1d-18 交付
Jira ``issue_updated`` 处理器。它们都挂到同一路由上，共用
:mod:`divine_api.services.webhook_receiver_service` 中的辅助函数来做 HMAC /
令牌 / 密钥校验、Redis SETNX 去重，以及门禁测试集选择的
解析。

webhook 接收端点**不经过**标准的 ``current_active_user`` /
``require_workspace_membership`` 链路——认证是按服务商的：
GitHub/GitLab 用签名令牌头（HMAC）；Jira 用 URL 内嵌密钥
（``?secret=<token>``），与 ``Integration.config['webhook_secret']`` 做
常数时间比较。租户作用域（工作区）从持有匹配密钥的 :class:`Integration` 行
解析；项目解析随后落到该工作区之下。签名/密钥不正确的请求
在任何数据库写入**之前**返回 401，使凭证填充式扫描无法消耗
去重 TTL 或审计日志。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, cast

from arq.connections import ArqRedis
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import write_audit
from divine_db.models.defect import Defect, ExternalIssue
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.runs import RunRepo
from divine_shared.domain.enums import DefectStatus, IntegrationKind, Role, RunTrigger

from divine_api.auth.db import get_async_session
from divine_api.deps.arq import get_arq
from divine_api.deps.dedup_redis import get_dedup_redis
from divine_api.deps.scope import TenantContext
from divine_api.integrations.base import IssueTrackerAdapter
from divine_api.integrations.jira_adapter import JiraAdapter
from divine_api.schemas.webhooks import (
    GithubPullRequestPayload,
    GithubPushPayload,
    GitlabMergeRequestPayload,
    GitlabPushPayload,
    JiraIssueUpdatedPayload,
    JiraSyncedResponse,
    WebhookEnqueuedResponse,
    WebhookIgnoredResponse,
    WebhookPingResponse,
)
from divine_api.services.run_service import RunService
from divine_api.services.webhook_receiver_service import (
    WebhookTenant,
    resolve_gating_selection,
    resolve_github_project,
    resolve_project_from_payload,
    resolve_workspace_by_secret,
    resolve_workspace_by_token,
    setnx_dedup,
    setnx_jira_dedup,
    verify_github_hmac,
)
from divine_api.ws.publisher import publish_event

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


# ARQ 队列名与 runner 共用。从
# :mod:`divine_api.routers.runs` 复制而来，以避免引入无关依赖。
_RUNS_QUEUE = "divine:runs"

# GitLab webhook 事件标识（即 ``X-Gitlab-Event`` 中发送的值）。
_GITLAB_PUSH_EVENT = "Push Hook"
_GITLAB_MR_EVENT = "Merge Request Hook"
# 按 plan-05b §M1d-17，只有这些 MR 动作才会入队执行。
_GITLAB_MR_ACTIONS_TRIGGERING_RUN: frozenset[str] = frozenset({"open", "reopen", "update"})

# GitHub webhook 事件标识（即 ``X-GitHub-Event`` 中发送的值）。
_GITHUB_PING_EVENT = "ping"
_GITHUB_PUSH_EVENT = "push"
_GITHUB_PULL_REQUEST_EVENT = "pull_request"
# 按 plan-05b §M1d-16，只有这些 PR 动作才会入队执行。
_GITHUB_PR_ACTIONS_TRIGGERING_RUN: frozenset[str] = frozenset({"opened", "synchronize", "reopened"})

# 我们唯一处理的 Jira 事件的稳定字符串。其他内容一律短路
# 为 200 ``unsupported_event`` 回复，这样订阅了每一种
# Jira 事件的测试/开发环境订阅不会因缺少处理器而报错。
_JIRA_EVENT_ISSUE_UPDATED = "jira:issue_updated"

# Jira 关联行在 ``external_issues.provider`` 上存储的服务商字符串。
_JIRA_EXTERNAL_PROVIDER = "jira"

# 终态 :class:`DefectStatus` 取值——它们会把 ``resolved_at`` 置上。其他
# 取值（重新打开、进行中）则把该列清回 ``NULL``。
_TERMINAL_STATUSES: frozenset[DefectStatus] = frozenset(
    {DefectStatus.RESOLVED, DefectStatus.CLOSED}
)


def _status_url(run_id: str) -> str:
    """刚入队执行的公开状态 URL。

    保持相对路径，使 api 前面的反向代理无需知道
    公开主机名：客户端把它拼到自己正在使用的基址上即可。
    """
    return f"/api/v1/runs/{run_id}"


@router.post(
    "/gitlab",
    responses={
        200: {"model": WebhookIgnoredResponse, "description": "Event accepted but no run enqueued"},
        202: {"model": WebhookEnqueuedResponse, "description": "Gating run enqueued"},
        401: {"description": "Token missing or mismatch"},
        404: {"description": "No matching project for the integration"},
    },
)
async def receive_gitlab(
    request: Request,
    response: Response,
    x_gitlab_token: Annotated[str | None, Header(alias="X-Gitlab-Token")] = None,
    x_gitlab_event: Annotated[str | None, Header(alias="X-Gitlab-Event")] = None,
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis = Depends(get_arq),
    dedup_redis: object = Depends(get_dedup_redis),
) -> WebhookEnqueuedResponse | WebhookIgnoredResponse:
    """处理 GitLab 入站 webhook。

    流程：

    1. 未签名 / 令牌错误的请求返回 401（常数时间比较
       位于 :func:`resolve_workspace_by_token`）。
    2. 按 ``X-Gitlab-Event`` 解析载荷；未知事件返回
       200 ``unsupported_event`` 且不入队。
    3. 从集成映射解析本地项目；缺失 → 404。
    4. 对 ``(project_id, commit_sha, trigger=WEBHOOK_GITLAB)`` 做 SETNX 去重；
       重复 → 200 ``duplicate``。
    5. 解析门禁选择；为空 → 200 ``no_gating_suite``。
    6. 经 :class:`RunService.create_run` 入队一次执行，带
       ``triggered_by="webhook:gitlab"`` 与 ``user_id=None``；返回 202。
    """
    # ---- 1. 令牌校验 --------------------------------------------------------
    if not x_gitlab_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="missing X-Gitlab-Token"
        )
    tenant = await resolve_workspace_by_token(
        session, kind=IntegrationKind.GITLAB, token=x_gitlab_token
    )
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid X-Gitlab-Token"
        )

    # ---- 2. 按事件类型解析载荷 ---------------------------------------------
    raw_body = await request.json()
    branch: str | None
    commit_sha: str
    mr_iid: int | None = None
    external_project_id: int | None = None
    external_path: str | None = None
    name: str

    if x_gitlab_event == _GITLAB_PUSH_EVENT:
        try:
            push = GitlabPushPayload.model_validate(raw_body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="invalid push payload"
            ) from exc
        branch = push.ref.removeprefix("refs/heads/") if push.ref else None
        commit_sha = push.commits[0].id if push.commits else (push.after or "")
        external_project_id = push.project.id if push.project is not None else push.project_id
        external_path = push.project.path_with_namespace if push.project is not None else None
        name = f"GitLab Push Hook: {branch}" if branch else "GitLab Push Hook"
    elif x_gitlab_event == _GITLAB_MR_EVENT:
        try:
            mr = GitlabMergeRequestPayload.model_validate(raw_body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="invalid merge request payload"
            ) from exc
        action = (mr.object_attributes.action or "").lower()
        if action not in _GITLAB_MR_ACTIONS_TRIGGERING_RUN:
            response.status_code = status.HTTP_200_OK
            return WebhookIgnoredResponse(reason="unsupported_action")
        branch = mr.object_attributes.source_branch
        last_commit = mr.object_attributes.last_commit or {}
        commit_sha_raw = last_commit.get("id") if isinstance(last_commit, dict) else None
        commit_sha = commit_sha_raw if isinstance(commit_sha_raw, str) else ""
        mr_iid = mr.object_attributes.iid
        external_project_id = mr.project.id if mr.project is not None else None
        external_path = mr.project.path_with_namespace if mr.project is not None else None
        name = f"GitLab MR Hook !{mr_iid}: {branch}" if mr_iid else "GitLab MR Hook"
    else:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="unsupported_event")

    # ---- 3. 项目查找 --------------------------------------------------------
    project = await resolve_project_from_payload(
        session,
        tenant=tenant,
        external_project_id=external_project_id,
        external_path=external_path,
    )
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")

    trigger_label = RunTrigger.WEBHOOK.value

    # ---- 4. 去重 ------------------------------------------------------------
    fresh = await setnx_dedup(
        dedup_redis,  # type: ignore[arg-type]
        project_id=project.id,
        commit_sha=commit_sha,
        trigger=trigger_label,
    )
    if not fresh:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="duplicate")

    # ---- 5. 门禁选择 --------------------------------------------------------
    selection = await resolve_gating_selection(session, project=project)
    if selection is None:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="no_gating_suite")

    # ---- 6. 入队执行 + 审计 -------------------------------------------------
    ctx = TenantContext(workspace_id=tenant.workspace_id, user_id="", role=Role.OWNER)
    svc = RunService(
        ctx=ctx,
        repo=RunRepo(session),
        project_repo=ProjectRepo(session),
    )
    try:
        run = await svc.create_run(
            project_id=project.id,
            name=name,
            selection=selection,
            branch=branch,
            commit_sha=commit_sha or None,
            env="staging",
            trigger=RunTrigger.WEBHOOK,
            user_id=None,
            mcp_routing_override=None,
            triggered_by="webhook:gitlab",
        )
    except ValueError as exc:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason=f"selection_invalid: {exc}")

    job = await arq.enqueue_job("run_test_case", run.id, _queue_name=_RUNS_QUEUE)
    if job is not None:
        await svc.attach_arq_job_id(run.id, job.job_id)

    await write_audit(
        session,
        workspace_id=tenant.workspace_id,
        user_id=None,
        action="webhook.gitlab.received",
        resource_type="run",
        resource_id=run.id,
        metadata={
            "event": x_gitlab_event,
            "integration_id": tenant.integration.id,
            "external_project_id": external_project_id,
            "external_path": external_path,
            "branch": branch,
            "commit_sha": commit_sha or None,
            "merge_request_iid": mr_iid,
        },
    )

    await session.commit()
    response.status_code = status.HTTP_202_ACCEPTED
    return WebhookEnqueuedResponse(
        run_id=run.id, public_id=run.public_id, status_url=_status_url(run.id)
    )


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------


@router.post(
    "/github",
    responses={
        200: {
            "description": (
                "Event accepted — either ``ping`` (`{pong: true}`) or an event "
                "the receiver intentionally drops (``{ignored: true, reason: ...}``)."
            ),
        },
        202: {"model": WebhookEnqueuedResponse, "description": "Gating run enqueued"},
        401: {"description": "Signature missing or HMAC mismatch"},
        404: {"description": "No matching project for the integration"},
    },
)
async def receive_github(
    request: Request,
    response: Response,
    x_hub_signature_256: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
    x_github_event: Annotated[str | None, Header(alias="X-GitHub-Event")] = None,
    x_github_delivery: Annotated[str | None, Header(alias="X-GitHub-Delivery")] = None,
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis = Depends(get_arq),
    dedup_redis: object = Depends(get_dedup_redis),
) -> WebhookEnqueuedResponse | WebhookIgnoredResponse | WebhookPingResponse:
    """处理 GitHub 入站 webhook。"""
    body_bytes = await request.body()

    if not x_hub_signature_256:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="missing X-Hub-Signature-256"
        )
    tenant = await verify_github_hmac(
        session, body=body_bytes, signature_header=x_hub_signature_256
    )
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid X-Hub-Signature-256"
        )

    if x_github_event == _GITHUB_PING_EVENT:
        response.status_code = status.HTTP_200_OK
        return WebhookPingResponse(pong=True)

    try:
        raw_body = await request.json()
    except ValueError as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="invalid json body"
        ) from exc

    branch: str | None
    commit_sha: str
    pr_number: int | None = None
    repo_full_name: str | None = None
    name: str

    if x_github_event == _GITHUB_PUSH_EVENT:
        try:
            push = GithubPushPayload.model_validate(raw_body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="invalid push payload"
            ) from exc
        if push.deleted is True:
            response.status_code = status.HTTP_200_OK
            return WebhookIgnoredResponse(reason="branch_deleted")
        branch = push.ref.removeprefix("refs/heads/") if push.ref else None
        commit_sha = push.after or ""
        repo_full_name = push.repository.full_name if push.repository is not None else None
        name = f"GitHub Push: {branch}" if branch else "GitHub Push"
    elif x_github_event == _GITHUB_PULL_REQUEST_EVENT:
        try:
            pr = GithubPullRequestPayload.model_validate(raw_body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="invalid pull_request payload"
            ) from exc
        action = (pr.action or "").lower()
        if action not in _GITHUB_PR_ACTIONS_TRIGGERING_RUN:
            response.status_code = status.HTTP_200_OK
            return WebhookIgnoredResponse(reason="unsupported_action")
        head = pr.pull_request.head if pr.pull_request is not None else None
        commit_sha = head.sha if head is not None and head.sha else ""
        branch = head.ref if head is not None else None
        pr_number = pr.number or (pr.pull_request.number if pr.pull_request is not None else None)
        repo_full_name = pr.repository.full_name if pr.repository is not None else None
        name = f"GitHub PR #{pr_number}: {branch}" if pr_number else "GitHub PR"
    else:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="unsupported_event")

    project = await resolve_github_project(session, tenant=tenant, repo_full_name=repo_full_name)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")

    trigger_label = RunTrigger.WEBHOOK.value

    fresh = await setnx_dedup(
        dedup_redis,  # type: ignore[arg-type]
        project_id=project.id,
        commit_sha=commit_sha,
        trigger=trigger_label,
    )
    if not fresh:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="duplicate")

    selection = await resolve_gating_selection(session, project=project)
    if selection is None:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="no_gating_suite")

    ctx = TenantContext(workspace_id=tenant.workspace_id, user_id="", role=Role.OWNER)
    svc = RunService(
        ctx=ctx,
        repo=RunRepo(session),
        project_repo=ProjectRepo(session),
    )
    try:
        run = await svc.create_run(
            project_id=project.id,
            name=name,
            selection=selection,
            branch=branch,
            commit_sha=commit_sha or None,
            env="staging",
            trigger=RunTrigger.WEBHOOK,
            user_id=None,
            mcp_routing_override=None,
            triggered_by="webhook:github",
        )
    except ValueError as exc:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason=f"selection_invalid: {exc}")

    job = await arq.enqueue_job("run_test_case", run.id, _queue_name=_RUNS_QUEUE)
    if job is not None:
        await svc.attach_arq_job_id(run.id, job.job_id)

    await write_audit(
        session,
        workspace_id=tenant.workspace_id,
        user_id=None,
        action="webhook.github.received",
        resource_type="run",
        resource_id=run.id,
        metadata={
            "event": x_github_event,
            "delivery": x_github_delivery,
            "integration_id": tenant.integration.id,
            "repository": repo_full_name,
            "branch": branch,
            "commit_sha": commit_sha or None,
            "pull_request_number": pr_number,
        },
    )

    await session.commit()
    response.status_code = status.HTTP_202_ACCEPTED
    return WebhookEnqueuedResponse(
        run_id=run.id, public_id=run.public_id, status_url=_status_url(run.id)
    )


# ---------------------------------------------------------------------------
# Jira
# ---------------------------------------------------------------------------


@router.post(
    "/jira",
    responses={
        200: {
            "model": WebhookIgnoredResponse,
            "description": "Event accepted but no update applied",
        },
        202: {"model": JiraSyncedResponse, "description": "Defect status synced from Jira"},
        401: {"description": "Secret missing or mismatch"},
        400: {"description": "Payload failed schema validation"},
    },
)
async def receive_jira(
    request: Request,
    response: Response,
    secret: Annotated[str | None, Query(description="URL 内嵌的 webhook 密钥")] = None,
    session: AsyncSession = Depends(get_async_session),
    dedup_redis: object = Depends(get_dedup_redis),
) -> JiraSyncedResponse | WebhookIgnoredResponse:
    """处理 Jira 入站 webhook（M1d-18）。"""
    # ---- 1. 密钥校验 --------------------------------------------------------
    if not secret:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing secret")
    tenant = await resolve_workspace_by_secret(session, kind=IntegrationKind.JIRA, secret=secret)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid secret")

    # ---- 2. 事件过滤（前置校验） -------------------------------------------
    raw_body_obj = await request.json()
    if not isinstance(raw_body_obj, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="payload must be a JSON object"
        )
    raw_body_jira: dict[str, object] = raw_body_obj
    event_name = raw_body_jira.get("webhookEvent")
    if event_name != _JIRA_EVENT_ISSUE_UPDATED:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="unsupported_event")

    # ---- 3. 载荷解析 --------------------------------------------------------
    try:
        payload = JiraIssueUpdatedPayload.model_validate(raw_body_jira)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="invalid issue_updated payload"
        ) from exc

    issue_key = payload.issue.key
    status_name = ""
    if payload.issue.fields is not None and payload.issue.fields.status is not None:
        status_name = payload.issue.fields.status.name or ""
    changelog_id = (payload.changelog.id if payload.changelog is not None else None) or ""
    correlation_id = changelog_id or None

    # ---- 4. 本地缺陷查找 ----------------------------------------------------
    defect = await _find_workspace_defect_by_external_key(
        session, workspace_id=tenant.workspace_id, external_key=issue_key
    )
    if defect is None:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="unknown_issue")

    # ---- 5. 经 JiraAdapter 映射状态 -----------------------------------------
    if not status_name:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="unmappable_status")
    adapter = _build_jira_adapter(request, tenant)
    mapped_status = adapter.map_external_status_to_defect_status(status_name)
    if mapped_status is None:
        await write_audit(
            session,
            workspace_id=tenant.workspace_id,
            user_id=None,
            action="defect.status_sync_skipped_unmappable",
            resource_type="defect",
            resource_id=defect.id,
            metadata={
                "external_status_name": status_name,
                "external_id": issue_key,
                "integration_id": tenant.integration.id,
                "correlation_id": correlation_id,
            },
        )
        await session.commit()
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="unmappable_status")

    # ---- 6. 去重 ------------------------------------------------------------
    fresh_jira = await setnx_jira_dedup(
        dedup_redis,  # type: ignore[arg-type]
        workspace_id=tenant.workspace_id,
        issue_key=issue_key,
        changelog_id=changelog_id,
    )
    if not fresh_jira:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="duplicate")

    # ---- 7. 幂等：无变化 ----------------------------------------------------
    from_status = defect.status
    if from_status == mapped_status:
        response.status_code = status.HTTP_200_OK
        return WebhookIgnoredResponse(reason="no_status_change")

    # ---- 8. 变更 + 审计 + WS ------------------------------------------------
    defect.status = mapped_status
    if mapped_status in _TERMINAL_STATUSES:
        if defect.resolved_at is None:
            defect.resolved_at = datetime.now(UTC)
    else:
        defect.resolved_at = None

    await write_audit(
        session,
        workspace_id=tenant.workspace_id,
        user_id=None,
        action="defect.status_synced_from_jira",
        resource_type="defect",
        resource_id=defect.id,
        metadata={
            "from_status": from_status.value,
            "to_status": mapped_status.value,
            "external_status_name": status_name,
            "external_id": issue_key,
            "integration_id": tenant.integration.id,
            "correlation_id": correlation_id,
        },
    )
    await session.commit()

    await publish_event(
        request,
        topic=f"workspace:{tenant.workspace_id}",
        event="defect.updated",
        data={
            "defectId": defect.id,
            "status": mapped_status.value,
            "severity": defect.severity.value,
            "assigneeUserId": str(defect.assignee_id) if defect.assignee_id else None,
        },
    )

    response.status_code = status.HTTP_202_ACCEPTED
    return JiraSyncedResponse(
        defect_id=defect.id,
        from_status=from_status.value,
        to_status=mapped_status.value,
    )


# ---------------------------------------------------------------------------
# 内部辅助函数（Jira）
# ---------------------------------------------------------------------------


async def _find_workspace_defect_by_external_key(
    session: AsyncSession, *, workspace_id: str, external_key: str
) -> Defect | None:
    """为某个 Jira 工单键解析本地 :class:`Defect`，按工作区限定作用域。"""
    stmt = (
        select(Defect)
        .join(ExternalIssue, ExternalIssue.defect_id == Defect.id)
        .where(
            ExternalIssue.provider == _JIRA_EXTERNAL_PROVIDER,
            ExternalIssue.external_id == external_key,
            Defect.workspace_id == workspace_id,
        )
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


def _build_jira_adapter(request: Request, tenant: WebhookTenant) -> IssueTrackerAdapter:
    """为解析出的租户集成构造 :class:`JiraAdapter`。"""
    factories = getattr(request.app.state, "adapter_factories", None)
    crypto = getattr(request.app.state, "integration_crypto", None)
    factory: Any = JiraAdapter
    if isinstance(factories, dict):
        candidate = factories.get(IntegrationKind.JIRA)
        if candidate is not None:
            factory = candidate
    if crypto is None:
        from divine_api.integrations.jira_adapter import _IdentityCrypto

        crypto = _IdentityCrypto()
    return cast(
        "IssueTrackerAdapter",
        factory(
            integration=tenant.integration,
            mcp_client=_NoopMcpClient(),
            crypto=crypto,
        ),
    )


class _NoopMcpClient:
    """用于「只做状态映射」调用路径的 MCP 客户端桩。"""

    async def invoke(
        self,
        *,
        provider: str,
        tool: str,
        arguments: dict[str, object],
        env_overrides: dict[str, str],
    ) -> dict[str, object]:
        raise RuntimeError(
            "JiraAdapter MCP client invoked from the webhook receiver — "
            "the receiver only uses the pure-Python status map; reaching this "
            "path means a future code change tried to call a remote Jira tool "
            "without wiring a real MCP client"
        )
