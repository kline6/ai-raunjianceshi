"""集成读取 + 写入端点（docs/API.md §3.9）——工作区作用域、密钥脱敏。

列表从不触碰密钥材料。详情只解密一次已存储的密钥，
且仅用于把末 4 位作为 ``hint`` 呈现——完整明文
绝不放入响应。这是唯一的解密读取路径，且只暴露
末尾（docs/API.md §3.9，方案 7g.2）。

M1d-19 增加写入接口面：``POST /integrations``、``PATCH /integrations/:id``、
``DELETE /integrations/:id``、``POST /integrations/:id/test``（对已有记录做测试
连接）、``POST /integrations/:id/sync``（仅限缺陷跟踪），以及保存前的
``POST /integrations/jira/test-connection`` 与 ``POST
/integrations/github/test-connection`` 校验器。所有写入按
``docs/API.md §3.9`` 由 ``Role.ADMIN`` 或 ``Role.OWNER`` 门禁。密钥以 AES-GCM
静态加密，经 :class:`divine_core.crypto.EncryptedBytes` 处理，并且绝不在
:class:`IntegrationRead` 中回显（只暴露 ``has_secrets: bool``）。
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.integration import Integration
from divine_db.repositories.integrations import IntegrationRepo
from divine_shared.domain.enums import IntegrationKind, Role

from divine_api.auth.db import get_async_session
from divine_api.deps.integrations import (
    PreSaveTestFactory,
    get_adapter_registry,
    get_notifier_factories,
    get_pre_save_github_factory,
    get_pre_save_jira_factory,
)
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.integrations.base import (
    AdapterAuthError,
    AdapterError,
    AdapterRateLimitError,
    AdapterRemoteError,
    AdapterTimeoutError,
    ConnectionTestResult,
)
from divine_api.integrations.registry import AdapterRegistry, NotifierFactory
from divine_api.schemas.integration import (
    ConnectionTestResponse,
    GitHubTestConnectionRequest,
    IntegrationCreate,
    IntegrationDetail,
    IntegrationListItem,
    IntegrationRead,
    IntegrationUpdate,
    JiraTestConnectionRequest,
    SecretsHint,
    SyncResult,
)
from divine_api.services.integration_service import (
    IntegrationKindUnsupportedError,
    IntegrationService,
)
from divine_api.ws.publisher import publish_event

router = APIRouter(prefix="/api/v1", tags=["integrations"])

# 每个变更端点共用的角色门禁（docs/API.md §3.9）。
_ADMIN_ROLES: set[Role] = {Role.ADMIN, Role.OWNER}
_admin_dep = require_role(_ADMIN_ROLES)


def _to_list_item(row: Integration) -> IntegrationListItem:
    return IntegrationListItem(
        id=row.id,
        workspace_id=row.workspace_id,
        kind=row.kind,
        name=row.name,
        status=row.status,
        has_secrets=row.secrets_encrypted is not None,
        last_synced_at=row.last_synced_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _secrets_hint(row: Integration) -> SecretsHint | None:
    """构造脱敏后的密钥块：不存在则为 ``None``，否则返回末 4 位提示。

    ``secrets_encrypted`` 是 ``EncryptedBytes`` 列，读取即解密出
    明文；我们只保留末 4 个字符，并立即丢弃其余部分。
    """
    plaintext = row.secrets_encrypted
    if plaintext is None:
        return None
    tail = plaintext[-4:] if len(plaintext) >= 4 else plaintext
    return SecretsHint(redacted=True, hint=f"…{tail}")


def _to_read(row: Integration) -> IntegrationRead:
    """构造写入路径的 :class:`IntegrationRead` DTO（不回显密钥）。"""
    return IntegrationRead(
        id=row.id,
        workspace_id=row.workspace_id,
        kind=row.kind,
        name=row.name,
        status=row.status,
        has_secrets=row.secrets_encrypted is not None,
        last_synced_at=row.last_synced_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        config=row.config,
    )


def _error_envelope(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    """按 docs/API.md §3 规定的规范 ``{"error": {...}}`` 载荷。"""
    return {"error": {"code": code, "message": message, "details": details}}


def _build_service(
    session: AsyncSession,
    ctx: TenantContext,
    *,
    adapter_registry: AdapterRegistry | None = None,
    notifier_factories: dict[IntegrationKind, NotifierFactory] | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> IntegrationService:
    return IntegrationService(
        ctx,
        IntegrationRepo(session),
        adapter_registry=adapter_registry,
        notifier_factories=notifier_factories,
        http_client=http_client,
    )


@router.get("/integrations", response_model=list[IntegrationListItem])
async def list_integrations(
    kind: IntegrationKind | None = Query(default=None),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> list[IntegrationListItem]:
    """列出工作区的集成（可按类型过滤）。"""
    rows = await IntegrationRepo(session).list_by_workspace(ctx.workspace_id, kind=kind)
    return [_to_list_item(r) for r in rows]


@router.get("/integrations/{integration_id}", response_model=IntegrationDetail)
async def get_integration(
    integration_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> IntegrationDetail:
    """返回带配置 + **已脱敏**密钥的集成；跨工作区时 404。"""
    row = await IntegrationRepo(session).get_by_id(integration_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    base = _to_list_item(row)
    return IntegrationDetail(
        **base.model_dump(),
        config=row.config,
        secrets=_secrets_hint(row),
    )


# ---------------------------------------------------------------------------
# 写入接口面——M1d-19
# ---------------------------------------------------------------------------


@router.post(
    "/integrations",
    response_model=IntegrationRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_integration(
    body: IntegrationCreate,
    request: Request,
    ctx: TenantContext = Depends(_admin_dep),
    session: AsyncSession = Depends(get_async_session),
) -> IntegrationRead:
    """接入一个新的集成。ADMIN/OWNER；密钥经 AES-GCM 加密；绝不回显。"""
    svc = _build_service(session, ctx)
    outcome = await svc.create(
        kind=body.kind,
        name=body.name,
        config=body.config,
        secrets=body.secrets,
    )
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    # 从数据库重新读取，使响应反映已提交的时间戳与
    # 翻转后的启用状态。一次往返——开销很低。
    row = await IntegrationRepo(session).get_by_id(outcome.out.id)
    assert row is not None, "integration row missing after commit"
    return _to_read(row)


@router.patch(
    "/integrations/{integration_id}",
    response_model=IntegrationRead,
)
async def update_integration(
    integration_id: str,
    body: IntegrationUpdate,
    request: Request,
    ctx: TenantContext = Depends(_admin_dep),
    session: AsyncSession = Depends(get_async_session),
) -> IntegrationRead:
    """修补一个集成。局部更新；未提供 ``secrets`` 时保留原有密钥块。"""
    svc = _build_service(session, ctx)
    secrets_present = "secrets" in body.model_fields_set
    outcome = await svc.update(
        integration_id,
        name=body.name,
        config=body.config,
        secrets=body.secrets,
        status=body.status,
        secrets_field_present=secrets_present,
    )
    if outcome is None:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    row = await IntegrationRepo(session).get_by_id(outcome.out.id)
    assert row is not None, "integration row missing after commit"
    return _to_read(row)


@router.delete(
    "/integrations/{integration_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_integration(
    integration_id: str,
    request: Request,
    ctx: TenantContext = Depends(_admin_dep),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """硬删除一个集成。ADMIN/OWNER。无请求体。"""
    svc = _build_service(session, ctx)
    outcome = await svc.delete(integration_id)
    if outcome is None:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return None


# ---------------------------------------------------------------------------
# 测试连接（对已有记录）
# ---------------------------------------------------------------------------


def _connection_test_to_response(result: ConnectionTestResult) -> ConnectionTestResponse:
    return ConnectionTestResponse(
        ok=result.ok,
        account_id=result.account_id,
        display_name=result.display_name,
        error=result.error,
    )


@router.post(
    "/integrations/{integration_id}/test",
    response_model=ConnectionTestResponse,
)
async def test_integration(
    integration_id: str,
    request: Request,
    ctx: TenantContext = Depends(_admin_dep),
    session: AsyncSession = Depends(get_async_session),
    adapter_registry: AdapterRegistry = Depends(get_adapter_registry),
    notifier_factories: dict[IntegrationKind, NotifierFactory] = Depends(get_notifier_factories),
) -> ConnectionTestResponse:
    """对已有集成的凭证做连通性冒烟测试。凭证有误时绝不返回 500。"""
    # 按请求新建 httpx 客户端开销很低，且能让 Slack 式通知器
    # 的调用与跨请求的连接复用隔离开。
    async with httpx.AsyncClient() as http_client:
        svc = _build_service(
            session,
            ctx,
            adapter_registry=adapter_registry,
            notifier_factories=notifier_factories,
            http_client=http_client,
        )
        try:
            result = await svc.test_connection(integration_id)
        except IntegrationKindUnsupportedError as exc:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=_error_envelope(
                    "INTEGRATION_KIND_UNSUPPORTED",
                    f"No adapter registered for integration kind '{exc.kind.value}'.",
                    {"kind": exc.kind.value},
                ),
            ) from exc
    if result is None:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event="integration.tested",
        data={"integrationId": integration_id, "ok": result.ok},
    )
    return _connection_test_to_response(result)


# ---------------------------------------------------------------------------
# 同步外部系统（仅限缺陷跟踪）
# ---------------------------------------------------------------------------


@router.post(
    "/integrations/{integration_id}/sync",
    response_model=SyncResult,
)
async def sync_integration(
    integration_id: str,
    request: Request,
    ctx: TenantContext = Depends(_admin_dep),
    session: AsyncSession = Depends(get_async_session),
    adapter_registry: AdapterRegistry = Depends(get_adapter_registry),
    notifier_factories: dict[IntegrationKind, NotifierFactory] = Depends(get_notifier_factories),
) -> SyncResult:
    """为每个已关联缺陷重新拉取外部状态；更新本地状态并报告冲突。"""
    async with httpx.AsyncClient() as http_client:
        svc = _build_service(
            session,
            ctx,
            adapter_registry=adapter_registry,
            notifier_factories=notifier_factories,
            http_client=http_client,
        )
        try:
            result = await svc.sync_external(integration_id)
        except IntegrationKindUnsupportedError as exc:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=_error_envelope(
                    "INTEGRATION_KIND_UNSUPPORTED",
                    f"Sync not supported for integration kind '{exc.kind.value}'.",
                    {"kind": exc.kind.value},
                ),
            ) from exc
    if result is None:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="integration not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event="integration.synced",
        data={
            "integrationId": integration_id,
            "synced": result.synced,
            "skipped": result.skipped,
            "conflicts": len(result.conflicts),
        },
    )
    return result


# ---------------------------------------------------------------------------
# 保存前凭证校验
# ---------------------------------------------------------------------------


async def _run_pre_save_test(
    factory: PreSaveTestFactory | None, body: dict[str, str], kind_label: str
) -> ConnectionTestResponse:
    """共用辅助函数：调用保存前工厂、捕获适配器错误、返回 DTO。"""
    if factory is None:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=_error_envelope(
                "INTEGRATION_KIND_UNSUPPORTED",
                f"Pre-save test factory for '{kind_label}' is not wired in this deployment.",
                {"kind": kind_label},
            ),
        )
    adapter = factory(body)
    try:
        result = await adapter.test_connection()
    except AdapterAuthError as exc:
        result = ConnectionTestResult(ok=False, error=f"AUTH: {exc}")
    except AdapterRateLimitError as exc:
        result = ConnectionTestResult(ok=False, error=f"RATE_LIMIT: {exc}")
    except AdapterTimeoutError as exc:
        result = ConnectionTestResult(ok=False, error=f"TIMEOUT: {exc}")
    except AdapterRemoteError as exc:
        result = ConnectionTestResult(ok=False, error=f"REMOTE: {exc}")
    except AdapterError as exc:
        result = ConnectionTestResult(ok=False, error=str(exc))
    return _connection_test_to_response(result)


@router.post(
    "/integrations/jira/test-connection",
    response_model=ConnectionTestResponse,
)
async def test_jira_pre_save(
    body: JiraTestConnectionRequest,
    _ctx: TenantContext = Depends(_admin_dep),
    factory: PreSaveTestFactory | None = Depends(get_pre_save_jira_factory),
) -> ConnectionTestResponse:
    """在持久化**之前**校验 Jira 凭证。绝不打印 ``jira_token``。"""
    return await _run_pre_save_test(
        factory,
        {
            "jira_url": body.jira_url,
            "jira_email": body.jira_email,
            "jira_token": body.jira_token,
            "jira_auth_type": body.jira_auth_type,
        },
        "JIRA",
    )


@router.post(
    "/integrations/github/test-connection",
    response_model=ConnectionTestResponse,
)
async def test_github_pre_save(
    body: GitHubTestConnectionRequest,
    _ctx: TenantContext = Depends(_admin_dep),
    factory: PreSaveTestFactory | None = Depends(get_pre_save_github_factory),
) -> ConnectionTestResponse:
    """在持久化**之前**校验 GitHub App 凭证。绝不打印 ``private_key_pem``。"""
    return await _run_pre_save_test(
        factory,
        {
            "app_installation_id": body.app_installation_id,
            "private_key_pem": body.private_key_pem,
        },
        "GITHUB",
    )
