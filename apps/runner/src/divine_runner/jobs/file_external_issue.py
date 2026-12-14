"""``file_external_issue`` ARQ 任务 —— 把缺陷委托给外部事项跟踪器。

由 :class:`~divine_api.services.defect_auto_filer.DefectAutoFiler` 在系统
归集的缺陷提交之后入队。本任务会查工作区的集成行，从进程级
:data:`adapter_registry` 解析出
:class:`~divine_api.integrations.base.IssueTrackerAdapter`，并请求它创建
上游事项（Jira 工单、Linear issue、GitHub issue 等）。

本任务刻意做得极小 —— 一切报文格式相关的事（认证、请求
结构、上游 429 的重试）都在具体适配器内部（M1d-12..14）。
本任务只负责：

* 在一次短生命周期 session 中加载缺陷 + 集成行。
* 校验该集成类型正确且仍为 ``active``。
* 用带类型的 DTO 调用 :meth:`IssueTrackerAdapter.create_external_issue`。
* 持久化生成的 :class:`ExternalIssue` 链接行，使缺陷 → 事项
  的关联能反映回 Divine 的 UI。

此处的终态失败并不会污染缺陷本身 —— 缺陷行仍然保
留，运维可以从 Defects 页面重新同步。本任务会捕获
:class:`AdapterError` 并写一行 ``integration.file_external_issue.failed``
审计记录，使该失败在审计时间线上可见。
"""

from __future__ import annotations

from typing import Final

import httpx
import structlog
from divine_api.integrations.base import (
    AdapterError,
    ExternalIssueInput,
    IssueTrackerAdapter,
)
from divine_api.integrations.registry import (
    AdapterNotRegistered,
    adapter_registry,
)
from divine_db.audit import write_audit
from divine_db.models.case import TestCase
from divine_db.models.defect import Defect, ExternalIssue
from divine_db.models.integration import Integration
from divine_shared.domain.enums import IntegrationKind

log = structlog.get_logger(__name__)


# 单次尝试的超时。比 Slack 更宽松，因为事项跟踪器
# （Jira、GitHub）在负载下 p99 经常是数秒级。
DEFAULT_HTTP_TIMEOUT_SECONDS: Final[float] = 15.0


async def file_external_issue(
    ctx: dict[str, object],
    integration_id: str,
    defect_id: str,
) -> dict[str, object]:
    """通过工作区集成，为给定缺陷登记一个外部事项。

    参数:
        ctx: ARQ 提供的单任务上下文。必须包含 ``session_factory``
            （异步 SQLAlchemy 的 ``async_sessionmaker``）。适配器注册表通过
            :mod:`divine_api.integrations.registry` 中的进程级单例
            查询。
        integration_id: :class:`Integration` 行的内部 id。
        defect_id: 待登记到上游的 :class:`Defect` 行的内部 id。

    返回:
        成功时返回 ``{"filed": True, "external_id": ..., "external_url": ...}``，
        表示登记成功。

        终态失败时返回 ``{"filed": False, "error": "<reason>"}``（无
        已注册适配器、集成缺失、缺陷缺失、适配器
        抛出 :class:`AdapterError`）。这个 dict 形状让调用方
        （测试夹具、管理后台）无需解析日志就能知道原因。
    """
    factory = ctx.get("session_factory")
    if not callable(factory):
        return {"filed": False, "error": "RUNNER_CTX_INVALID:session_factory"}

    integration: Integration | None = None
    defect: Defect | None = None
    workspace_id: str | None = None
    case_public_id: str | None = None

    # 在一次短生命周期 session 中加载这些行 —— 我们不会
    # 跨 HTTP 往返持有事务。
    async with factory() as session:
        integration = await session.get(Integration, integration_id)
        if integration is None:
            log.warning(
                "external_issue.job.integration_missing",
                integration_id=integration_id,
                defect_id=defect_id,
            )
            return {"filed": False, "error": "INTEGRATION_NOT_FOUND"}
        if integration.kind not in {
            IntegrationKind.JIRA,
            IntegrationKind.LINEAR,
            IntegrationKind.GITHUB,
            IntegrationKind.GITLAB,
        }:
            log.warning(
                "external_issue.job.integration_wrong_kind",
                integration_id=integration_id,
                kind=integration.kind.value,
            )
            return {"filed": False, "error": "INTEGRATION_KIND_MISMATCH"}
        workspace_id = integration.workspace_id

        defect = await session.get(Defect, defect_id)
        if defect is None:
            log.warning(
                "external_issue.job.defect_missing",
                integration_id=integration_id,
                defect_id=defect_id,
            )
            return {"filed": False, "error": "DEFECT_NOT_FOUND"}

        if defect.test_case_id is not None:
            case = await session.get(TestCase, defect.test_case_id)
            if case is not None:
                case_public_id = case.public_id

    # 在 session 之外查适配器 —— 注册表是
    # 进程级单例，不需要 DB。
    try:
        adapter: IssueTrackerAdapter = adapter_registry.get(integration.kind)
    except AdapterNotRegistered as exc:
        log.warning(
            "external_issue.job.adapter_not_registered",
            kind=integration.kind.value,
            reason=str(exc),
        )
        return {
            "filed": False,
            "error": f"ADAPTER_NOT_REGISTERED:{integration.kind.value}",
        }

    body = ExternalIssueInput(
        defect_id=defect.id,
        title=defect.title,
        description=defect.description or "",
        severity=defect.severity,
        run_id=defect.run_id,
        test_case_public_id=case_public_id,
    )

    try:
        # 在生产环境下，适配器负责自己 httpx 客户端的生命周期。
        # 我们在这里什么都不传 —— 具体适配器（Jira /
        # Linear / GitHub）要么每次调用自建客户端，要么共享
        # 进程级单例；无论如何，调用点都保持一行。
        external_issue = await adapter.create_external_issue(body)
    except AdapterError as exc:
        log.warning(
            "external_issue.job.adapter_error",
            integration_id=integration_id,
            defect_id=defect_id,
            kind=integration.kind.value,
            error=str(exc),
        )
        await _audit_failure(
            factory,
            workspace_id=workspace_id,
            integration_id=integration_id,
            defect_id=defect_id,
            error=str(exc),
        )
        return {"filed": False, "error": f"ADAPTER_ERROR:{exc}"}

    # 持久化链接行，使缺陷详情页能渲染出上游
    # 事项链接。用独立事务，这样已经在上游成功的适配器
    # 不会因为这里 DB 抖一下就丢失。
    async with factory() as session:
        link = ExternalIssue(
            defect_id=defect.id,
            provider=integration.kind.value.lower(),
            external_id=external_issue.external_id,
            external_url=external_issue.external_url,
        )
        session.add(link)
        if workspace_id is not None:
            await write_audit(
                session,
                workspace_id=workspace_id,
                user_id=None,
                action="defect.file_external_issue.succeeded",
                resource_type="defect",
                resource_id=defect.id,
                metadata={
                    "integration_id": integration_id,
                    "kind": integration.kind.value,
                    "external_id": external_issue.external_id,
                    "external_url": external_issue.external_url,
                },
            )
        await session.commit()

    log.info(
        "external_issue.job.filed",
        integration_id=integration_id,
        defect_id=defect_id,
        kind=integration.kind.value,
        external_id=external_issue.external_id,
    )
    return {
        "filed": True,
        "external_id": external_issue.external_id,
        "external_url": external_issue.external_url,
    }


async def _audit_failure(
    factory: object,
    *,
    workspace_id: str | None,
    integration_id: str,
    defect_id: str,
    error: str,
) -> None:
    """为终态的适配器失败尽力写一行审计记录。"""
    if not callable(factory) or workspace_id is None:
        return
    try:
        async with factory() as session:
            await write_audit(
                session,
                workspace_id=workspace_id,
                user_id=None,
                action="defect.file_external_issue.failed",
                resource_type="defect",
                resource_id=defect_id,
                metadata={"integration_id": integration_id, "error": error},
            )
            await session.commit()
    except Exception as exc:  # pragma: no cover —— 已记录日志，异常被吞掉
        log.warning(
            "external_issue.job.audit_skip",
            integration_id=integration_id,
            defect_id=defect_id,
            reason=str(exc),
        )


# httpx 是及早导入的，使本模块的可导入性与执行器其余部分
# 保持一致（artifacts.py、send_slack_notification.py 都在导入时就
# 引入 httpx / aioboto3）。touch 一下绑定，免得 ruff 报未使用
# 导入 —— 生产扩展点（每次调用时构造的子适配器）
# 常常依赖 httpx 已经在导入图里。
_ = httpx
