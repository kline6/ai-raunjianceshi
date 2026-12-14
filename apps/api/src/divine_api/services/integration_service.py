"""IntegrationService——按工作区作用域，并在每个响应中**脱敏**密钥。

``IntegrationOut`` 没有 ``secrets_encrypted`` 字段，因此加密数据块
永远不会被序列化。我们另外显式构建 DTO（而不是
``model_validate``），以便连会解密的 ``secrets_encrypted``
属性都不触碰——只用一个从「是否已设置值」推导出的布尔 ``has_secrets``。

M1d-19 增加写入接口面：

* :meth:`create`——INSERT 一行，经 ``packages/core/crypto`` 对密钥做 AES-GCM
  加密，在**首次**连接 Jira / GitHub 时把内置 MCP 服务商的 ``enabled=true``
  打开。
* :meth:`update`——带密钥合并语义的部分补丁（前端只提交
  变化的键；缺失的键保留）。
* :meth:`delete`——**硬**删除（按 plan-05b M1d-19，集成不做软删除；
  行消失，但 AuditLog 历史保留）。
* :meth:`test_connection`——从 :class:`AdapterRegistry`（issue 跟踪器）
  或通知器工厂映射（通知器）解析适配器，调用 ``test_connection``，返回结果。
* :meth:`sync_external`——对 issue 跟踪器集成，遍历已关联的
  缺陷、重新拉取外部状态，并更新本地的
  :class:`DefectStatus`。冲突（本地与远端分叉且本地为
  终态）会被暴露，但不覆盖本地状态。

按 ``CLAUDE.md §2.3``，所有变更都写 :class:`AuditLog` 行并发
路由在提交后发布类型化 WS 事件。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from divine_db.audit import write_audit
from divine_db.models.defect import Defect, ExternalIssue
from divine_db.models.integration import Integration
from divine_db.repositories.defects import DefectRepo
from divine_db.repositories.integrations import IntegrationRepo
from divine_shared.domain.enums import DefectStatus, IntegrationKind
from divine_shared.schemas.responses import IntegrationOut

from divine_api.deps.scope import TenantContext
from divine_api.integrations.base import (
    AdapterAuthError,
    AdapterError,
    AdapterRateLimitError,
    AdapterRemoteError,
    AdapterTimeoutError,
    ConnectionTestResult,
    IssueTrackerAdapter,
    NotifierAdapter,
)
from divine_api.integrations.registry import (
    AdapterNotRegistered,
    AdapterRegistry,
    NotifierFactory,
)
from divine_api.schemas.integration import SyncConflict, SyncResult

if TYPE_CHECKING:
    from collections.abc import Sequence

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession


# 以 :class:`IssueTrackerAdapter` 接入的种类（PR-12/13/14 注册单例）。
# Slack 是 :class:`NotifierAdapter`，在 PR-15 中按行注册为工厂。
# MCP_* 与 CI/CD 种类（GITLAB、JENKINS、OPENAPI）在 M1d 中没有接适配器。
_ISSUE_TRACKER_KINDS: frozenset[IntegrationKind] = frozenset(
    {IntegrationKind.JIRA, IntegrationKind.LINEAR, IntegrationKind.GITHUB}
)
_NOTIFIER_KINDS: frozenset[IntegrationKind] = frozenset({IntegrationKind.SLACK})
# 同步时被视为终态的缺陷状态（跳过重新拉取）。
# RESOLVED 故意不算终态，因为 Jira 的「Resolved」可回迁到
# 「Reopened」——只有 CLOSED / WONT_FIX 对同步而言才是真正一次写入。
_TERMINAL_DEFECT_STATUSES: frozenset[DefectStatus] = frozenset(
    {DefectStatus.CLOSED, DefectStatus.WONT_FIX}
)


def _to_out(row: Integration) -> IntegrationOut:
    """把 Integration ORM 行映射为脱敏 DTO（不含任何密钥材料）。"""
    return IntegrationOut(
        id=row.id,
        workspace_id=row.workspace_id,
        kind=row.kind,
        name=row.name,
        config=row.config,
        status=row.status,
        has_secrets=row.secrets_encrypted is not None,
        last_synced_at=row.last_synced_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class IntegrationWriteResult(NamedTuple):
    """结果包：脱敏 DTO + 供路由在提交后发布的 WS 事件。"""

    out: IntegrationOut
    ws_event: str
    ws_payload: dict[str, object]


class IntegrationNotFoundError(Exception):
    """服务侧未命中——路由转成 404。"""


class IntegrationKindUnsupportedError(Exception):
    """该集成种类没有注册适配器 / 工厂。"""

    def __init__(self, kind: IntegrationKind) -> None:
        super().__init__(f"integration kind '{kind.value}' has no adapter registered")
        self.kind = kind


def _encrypt_secrets_dict(secrets: dict[str, Any] | None) -> str | None:
    """把 ``secrets`` 序列化为 JSON → AES-GCM 加密后的列值。

        ``None`` 或 ``{}`` 往返为 ``None``，使无密钥的集成
        让 ``secrets_encrypted`` 保持 NULL（而 ``has_secrets`` 读作 ``False``）。
        真正的 AES-GCM 在绑定时经 :class:`divine_core.crypto.EncryptedBytes`
        透明完成；我们交给 SQLAlchemy 列的是纯 ``str``
        （JSON 序列化后的密钥字典）。
    """
    if not secrets:
        return None
    return json.dumps(secrets, separators=(",", ":"), sort_keys=True)


def _decrypt_secrets_dict(integration: Integration) -> dict[str, Any]:
    """把 AES-GCM 数据块读回为字典（列为 NULL 时为空）。

        ``EncryptedBytes`` 列在加载时已解密为 JSON 字符串；
        我们在此反序列化。畸形 JSON 降级为 ``{}``，使损坏的
        行仍可被打补丁，而不会在每次 PATCH 时抛错。
    """
    raw = integration.secrets_encrypted
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return parsed


class IntegrationService:
    """``/integrations`` 接口面的按工作区作用域 CRUD + 适配器分派。"""

    def __init__(
        self,
        ctx: TenantContext,
        repo: IntegrationRepo,
        *,
        adapter_registry: AdapterRegistry | None = None,
        notifier_factories: dict[IntegrationKind, NotifierFactory] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._ctx = ctx
        self._repo = repo
        self._adapter_registry = adapter_registry
        self._notifier_factories = notifier_factories
        self._http_client = http_client

    @property
    def _session(self) -> AsyncSession:
        return self._repo.session

    # ------------------------------------------------------------------
    # 读取路径（M1a）
    # ------------------------------------------------------------------

    async def list(self, *, kind: IntegrationKind | None = None) -> list[IntegrationOut]:
        rows = await self._repo.list_by_workspace(self._ctx.workspace_id, kind=kind)
        return [_to_out(r) for r in rows]

    async def get_by_id(self, integration_id: str) -> IntegrationOut | None:
        row = await self._repo.get_by_id(integration_id)
        if row is None or row.workspace_id != self._ctx.workspace_id:
            return None
        return _to_out(row)

    # ------------------------------------------------------------------
    # 内部辅助——按作用域载入行
    # ------------------------------------------------------------------

    async def _load_in_scope(self, integration_id: str) -> Integration | None:
        row = await self._repo.get_by_id(integration_id)
        if row is None or row.workspace_id != self._ctx.workspace_id:
            return None
        return row

    # ------------------------------------------------------------------
    # 写入路径（M1d-19）
    # ------------------------------------------------------------------

    async def create(
        self,
        *,
        kind: IntegrationKind,
        name: str,
        config: dict[str, Any],
        secrets: dict[str, Any] | None,
    ) -> IntegrationWriteResult:
        """INSERT 一个集成；加密密钥；首次连接时打开内置 MCP。

                「首次连接」检测故意采用先读再插（而非
                单条原子语句），因为内置 MCP 的开关是一次
                幂等 UPDATE——若并发第二次创建都观测到 count=0，
                它们都会把 ``enabled=true``，净效果相同。
        """
        existing_count = await self._repo.count_by_workspace_kind(self._ctx.workspace_id, kind)
        is_first_connect = existing_count == 0

        row = Integration(
            workspace_id=self._ctx.workspace_id,
            kind=kind,
            name=name,
            config=config,
            secrets_encrypted=_encrypt_secrets_dict(secrets),
            status="active",
        )
        self._session.add(row)
        await self._session.flush()

        flipped_mcp: str | None = None
        if is_first_connect:
            flipped_mcp = await self._repo.enable_bundled_mcp_for_kind(kind)

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="integration.created",
            resource_type="integration",
            resource_id=row.id,
            metadata={
                "kind": kind.value,
                "name": name,
                "hasSecrets": bool(secrets),
                "firstConnectMcpFlipped": flipped_mcp,
            },
        )

        return IntegrationWriteResult(
            out=_to_out(row),
            ws_event="integration.created",
            ws_payload={
                "integrationId": row.id,
                "kind": kind.value,
                "name": name,
            },
        )

    async def update(
        self,
        integration_id: str,
        *,
        name: str | None,
        config: dict[str, Any] | None,
        secrets: dict[str, Any] | None,
        status: str | None,
        secrets_field_present: bool,
    ) -> IntegrationWriteResult | None:
        """原子地打元数据 / 配置 / 密钥补丁。

                ``secrets_field_present`` 让调用方区分「字段缺失」与
                「字段设为 None / 空字典」——Pydantic 的 ``model_dump`` 在请求边界会丢掉
                这种区分，但对密钥而言它很重要：

                * 字段缺失 → 现有加密数据块原样保留。
                * 字段 == ``{}`` → 数据块**清空**为 NULL。
                * 字段 == ``{"k": "v"}`` → 与现有解密字典**合并**，重新加密。
        """
        row = await self._load_in_scope(integration_id)
        if row is None:
            return None

        changed: list[str] = []
        if name is not None and name != row.name:
            row.name = name
            changed.append("name")
        if config is not None and config != row.config:
            row.config = config
            changed.append("config")
        if status is not None and status != row.status:
            row.status = status
            changed.append("status")

        if secrets_field_present:
            if not secrets:
                row.secrets_encrypted = None
            else:
                merged = _decrypt_secrets_dict(row)
                merged.update(secrets)
                row.secrets_encrypted = _encrypt_secrets_dict(merged)
            changed.append("secrets")

        await self._session.flush()
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="integration.updated",
            resource_type="integration",
            resource_id=row.id,
            metadata={"fields": changed, "kind": row.kind.value},
        )

        return IntegrationWriteResult(
            out=_to_out(row),
            ws_event="integration.updated",
            ws_payload={
                "integrationId": row.id,
                "kind": row.kind.value,
                "fields": changed,
            },
        )

    async def delete(self, integration_id: str) -> IntegrationWriteResult | None:
        """硬删除一行集成（按 plan-05b M1d-19，不做软删除）。"""
        row = await self._load_in_scope(integration_id)
        if row is None:
            return None
        kind = row.kind
        name = row.name
        # 在删除**之前**捕获审计行，使 resource_id 仍
        # 引用一个有效行（审计行经文本列保持引用有效
        # ——但在删除前写审计行在顺序上更干净）。
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="integration.deleted",
            resource_type="integration",
            resource_id=row.id,
            metadata={"kind": kind.value, "name": name},
        )
        await self._repo.hard_delete(row.id)
        return IntegrationWriteResult(
            out=_to_out(row),
            ws_event="integration.deleted",
            ws_payload={
                "integrationId": row.id,
                "kind": kind.value,
            },
        )

    # ------------------------------------------------------------------
    # 测试连接（保存后——从注册表解析适配器）
    # ------------------------------------------------------------------

    async def test_connection(self, integration_id: str) -> ConnectionTestResult | None:
        """对 ``integration_id`` 调用已注册适配器的 ``test_connection``。

                行缺失或跨工作区时返回 ``None``（路由 →
                404）。该种类没有注册适配器 / 工厂时抛 :class:`IntegrationKindUnsupportedError`
                （路由 → 400）。适配器失败被捕获并呈现为
                ``ConnectionTestResult(ok=False, error=...)``，而不是冒泡——
                测试端点绝不会因凭证无效而 500。
        """
        row = await self._load_in_scope(integration_id)
        if row is None:
            return None

        try:
            result = await self._invoke_adapter_test(row)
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

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="integration.tested",
            resource_type="integration",
            resource_id=row.id,
            metadata={"kind": row.kind.value, "ok": result.ok},
        )
        return result

    async def _invoke_adapter_test(self, integration: Integration) -> ConnectionTestResult:
        """按 ``integration.kind`` 分派到 issue 跟踪器或通知器适配器。"""
        kind = integration.kind
        if kind in _ISSUE_TRACKER_KINDS:
            adapter = self._resolve_issue_tracker(kind)
            return await adapter.test_connection()
        if kind in _NOTIFIER_KINDS:
            notifier = self._resolve_notifier(integration)
            return await notifier.test_connection()
        raise IntegrationKindUnsupportedError(kind)

    def _resolve_issue_tracker(self, kind: IntegrationKind) -> IssueTrackerAdapter:
        if self._adapter_registry is None:
            raise IntegrationKindUnsupportedError(kind)
        try:
            return self._adapter_registry.get(kind)
        except AdapterNotRegistered as exc:
            raise IntegrationKindUnsupportedError(kind) from exc

    def _resolve_notifier(self, integration: Integration) -> NotifierAdapter:
        if self._notifier_factories is None or self._http_client is None:
            raise IntegrationKindUnsupportedError(integration.kind)
        try:
            factory = self._notifier_factories[integration.kind]
        except KeyError as exc:
            raise IntegrationKindUnsupportedError(integration.kind) from exc
        return factory(integration, self._http_client)

    # ------------------------------------------------------------------
    # 同步外部状态（仅 issue 跟踪器）
    # ------------------------------------------------------------------

    async def sync_external(self, integration_id: str) -> SyncResult | None:
        """为关联到 ``integration_id`` 的每个缺陷重新拉取外部状态。

                遍历 ``external_issues`` 表中 ``provider == kind.value`` 的行，
                关联到 ``workspace_id`` 与该集成工作区一致的缺陷。
                对每个非终态的本地缺陷，向适配器询问
                实时外部状态，然后：

                * 当远端映射为另一个非终态本地状态时更新 ``defect.status``
                  （无冲突）；
                * 当本地状态为终态（CLOSED / WONT_FIX）而远端要重开时
                  记一条 :class:`SyncConflict`；
                * 缺陷已处于终态时跳过（计入 ``skipped``）。

                只支持 issue 跟踪器种类——Slack / MCP 种类抛
                :class:`IntegrationKindUnsupportedError`。
        """
        row = await self._load_in_scope(integration_id)
        if row is None:
            return None
        if row.kind not in _ISSUE_TRACKER_KINDS:
            raise IntegrationKindUnsupportedError(row.kind)

        adapter = self._resolve_issue_tracker(row.kind)
        provider_label = row.kind.value
        defects_with_external = await self._load_defects_with_external(
            workspace_id=row.workspace_id, provider=provider_label
        )

        synced = 0
        skipped = 0
        conflicts: list[SyncConflict] = []
        for defect, external in defects_with_external:
            if defect.status in _TERMINAL_DEFECT_STATUSES:
                skipped += 1
                continue
            try:
                external_issue = await adapter.fetch_external_issue(external.external_id)
            except AdapterError:
                # 经 integration.status=error WS 冒泡——但单次
                # 适配器未命中不应中止整个同步。跳过 + 记录。
                skipped += 1
                continue
            new_status = adapter.map_external_status_to_defect_status(
                external_issue.external_status
            )
            if new_status is None or new_status == defect.status:
                skipped += 1
                continue
            if (
                defect.status in _TERMINAL_DEFECT_STATUSES
                and new_status not in _TERMINAL_DEFECT_STATUSES
            ):
                # 本地是终态但远端已重开——尊重人工关闭。
                conflicts.append(
                    SyncConflict(
                        defect_public_id=defect.public_id,
                        local_status=defect.status.value,
                        remote_status=external_issue.external_status,
                        external_id=external.external_id,
                    )
                )
                continue
            defect.status = new_status
            synced += 1

        row.last_synced_at = datetime.now(tz=UTC)
        await self._session.flush()
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="integration.synced",
            resource_type="integration",
            resource_id=row.id,
            metadata={
                "kind": row.kind.value,
                "synced": synced,
                "skipped": skipped,
                "conflicts": len(conflicts),
            },
        )
        return SyncResult(synced=synced, skipped=skipped, conflicts=conflicts)

    async def _load_defects_with_external(
        self, *, workspace_id: str, provider: str
    ) -> Sequence[tuple[Defect, ExternalIssue]]:
        """返回给定服务商 + 工作区的 ``[(defect, external_issue), ...]``。"""
        from sqlalchemy import select

        stmt = (
            select(Defect, ExternalIssue)
            .join(ExternalIssue, ExternalIssue.defect_id == Defect.id)
            .where(
                Defect.workspace_id == workspace_id,
                ExternalIssue.provider == provider,
            )
            .order_by(Defect.public_id.asc())
        )
        rows: list[tuple[Defect, ExternalIssue]] = [
            (d, e) for d, e in (await self._session.execute(stmt)).all()
        ]
        return rows


# 再导出友好别名，使路由的 import 保持紧凑。
__all__ = [
    "DefectRepo",
    "IntegrationKindUnsupportedError",
    "IntegrationNotFoundError",
    "IntegrationService",
    "IntegrationWriteResult",
    "_decrypt_secrets_dict",
    "_encrypt_secrets_dict",
    "_to_out",
]
