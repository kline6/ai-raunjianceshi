"""``send_slack_notification`` ARQ 任务 —— 为一个缺陷推送 Slack 通知。

本任务是 :class:`DefectAutoFiler`（M1d-10
PR —— 接上入队逻辑）与 :class:`~divine_api.integrations.slack_adapter.SlackAdapter`
（M1d-15 —— 本 PR —— 交付报文格式）之间唯一有副作用的接线。把入队从
缺陷登记事务里拆出来，意味着即使 Slack 缓慢 / 不可达，
面向用户的缺陷 API 依然很快（在 API SLA 之内）；下面的重试策略
能吸收 Slack 的瞬时故障，而不会把它们拖累到 API。

重试策略：

* ``max_tries=5``（总共 5 次尝试）。
* ``backoff_seconds=[2, 4, 8, 16, 32]`` —— 指数退避，抖动由
  ARQ 自己的任务分派器实现。
* 终态失败（所有重试耗尽）时，任务会把集成标记为
  ``status=error``，发出 ``workspace:<wsId>`` 的 ``integration.error`` WS
  事件，并写一行审计。

本任务刻意做得极小，可测试的主体因此落在
:class:`SlackAdapter`（Block Kit 渲染、严重级别颜色矩阵），并由
``apps/api/tests/test_slack_adapter.py`` 覆盖。任务层测试
（``apps/runner/tests/test_send_slack_notification_job.py``）覆盖重试 +
终态失败语义。
"""

from __future__ import annotations

import json
from typing import Any, Final, cast

import httpx
import structlog
from divine_api.integrations.base import (
    AdapterError,
    DefectEvent,
    NotificationResult,
)
from divine_api.integrations.registry import (
    NotifierFactoryNotRegistered,
    get_notifier_factory,
)
from divine_db.models.defect import Defect
from divine_db.models.integration import Integration
from divine_shared.domain.enums import IntegrationKind

log = structlog.get_logger(__name__)


# ARQ 指数退避时间表。以下标 ``job_try``（1 起始）索引；第
# ``n`` 次尝试在重新分派前等待 ``BACKOFF_SECONDS[n - 1]`` 秒。五个
# 条目与 ``max_tries=5`` 对应。
BACKOFF_SECONDS: Final[tuple[int, ...]] = (2, 4, 8, 16, 32)

# ARQ 应运行的尝试次数上限，超过即视为终态失败。
# ARQ worker 会从任务上读取它（``Retry(defer=...)`` 的重新入队不
# 计入；我们使用裸 ``Retry``，因此每次尝试都会被计入）。
JOB_MAX_TRIES: Final[int] = 5


async def send_slack_notification(
    ctx: dict[str, object],
    integration_id: str,
    defect_id: str,
) -> dict[str, object]:
    """发送一条 Slack 通知。

    参数:
        ctx: ARQ 提供的单任务上下文。必须包含 ``session_factory``
            （异步 SQLAlchemy 的 ``async_sessionmaker``）与 ``redis``（用于
            ``integration.error`` WS 事件的广播通道）。共享的
            :class:`httpx.AsyncClient` 按任务创建，因为执行器并不在
            ``ctx`` 上常驻一个（MCP 层有自己的传输
            栈，除此外并不使用 httpx）。
        integration_id: Slack :class:`Integration` 行的内部 id。
        defect_id: 待渲染的 :class:`Defect` 行的内部 id。

    返回:
        成功时返回 ``{"sent": True}``。

        终态失败（重试次数耗尽）时返回 ``{"sent": False, "error": "<reason>"}`` ——
        这个 dict 形状让调用方（测试夹具、
        管理后台）无需解析日志就能知道原因。

    任务在瞬时失败（超时、非 200）时会重新抛出 :class:`AdapterError`，
    以便 ARQ 的重试机制接管；最后一次尝试的
    异常会被捕获、映射为终态失败记录并吞掉，
    使 worker 不会在一个永久损坏的 webhook 上打转。
    """
    factory = ctx.get("session_factory")
    redis_client = ctx.get("redis")
    if not callable(factory):
        return {"sent": False, "error": "RUNNER_CTX_INVALID:session_factory"}

    # 解析当前尝试序号 —— 1 起始，缺失时默认 1
    # （直接调用任务的测试夹具通常不传 ``job_try``）。
    job_try_raw = ctx.get("job_try", 1)
    job_try = job_try_raw if isinstance(job_try_raw, int) else 1
    is_terminal_attempt = job_try >= JOB_MAX_TRIES

    integration: Integration | None = None
    workspace_id: str | None = None
    last_error: str | None = None

    try:
        # 在一次短生命周期 session 中加载 + 校验集成和缺陷，
        # 这样我们就不会在 HTTP 往返期间一直开着事务。我们
        # 直接用 ``session.get``（而不是走 repo），因为执行器
        # 在 ``run_test_case`` 里对 ``Project`` 已经是这么做的，
        # 且跳过 repo 能让测试桩需要实现的
        # session 表面积保持很小。
        async with factory() as session:
            integration = await session.get(Integration, integration_id)
            if integration is None:
                log.warning(
                    "slack.job.integration_missing",
                    integration_id=integration_id,
                    defect_id=defect_id,
                )
                return {"sent": False, "error": "INTEGRATION_NOT_FOUND"}
            if integration.kind is not IntegrationKind.SLACK:
                log.warning(
                    "slack.job.integration_wrong_kind",
                    integration_id=integration_id,
                    kind=integration.kind.value,
                )
                return {"sent": False, "error": "INTEGRATION_KIND_MISMATCH"}
            workspace_id = integration.workspace_id

            defect = await session.get(Defect, defect_id)
            if defect is None:
                log.warning(
                    "slack.job.defect_missing",
                    integration_id=integration_id,
                    defect_id=defect_id,
                )
                return {"sent": False, "error": "DEFECT_NOT_FOUND"}

            event = _build_defect_event(defect)

        # 在 session 之外解密密钥并构造适配器，使 HTTP
        # 往返（可能卡在 Slack 的 TLS 握手上）不会占着
        # 一个 DB 连接。
        secrets = _decrypt_secrets(integration)
        config: dict[str, Any] = dict(integration.config) if integration.config else {}

        # 执行器不常驻长生命周期的 httpx 客户端；每个任务一个
        # 是可以接受的，因为通知是突发式的（由缺陷触发），而非
        # 高频。``async with`` 保证传输层一定被释放，
        # 即使适配器抛出异常也一样。
        async with httpx.AsyncClient() as http_client:
            factory_callable = get_notifier_factory(IntegrationKind.SLACK)
            adapter = factory_callable(integration, http_client)
            result: NotificationResult = await adapter.send_notification(
                event,
                config=config,
                secrets=secrets,
            )

        if result.sent:
            log.info(
                "slack.job.sent",
                integration_id=integration_id,
                defect_id=defect_id,
                attempt=job_try,
            )
            return {"sent": True}

        # 适配器返回 ``sent=False`` 却没有抛异常。按瞬时故障处理，
        # 让 ARQ 重试直到次数耗尽。
        last_error = result.error or "Slack adapter returned sent=False"
        raise AdapterError(last_error)

    except NotifierFactoryNotRegistered as exc:
        # API 进程没有注册 SlackAdapter 工厂 —— 这意味着
        # 执行器跑的 API 镜像是旧版。属于终态：重试
        # 也无济于事。
        log.error("slack.job.factory_missing", reason=str(exc))
        await _mark_terminal_failure(
            factory,
            redis_client,
            integration=integration,
            workspace_id=workspace_id,
            defect_id=defect_id,
            error=f"Slack factory not registered: {exc}",
        )
        return {"sent": False, "error": f"NOTIFIER_FACTORY_MISSING:{exc}"}

    except AdapterError as exc:
        last_error = str(exc)
        if is_terminal_attempt:
            log.warning(
                "slack.job.terminal_failure",
                integration_id=integration_id,
                defect_id=defect_id,
                attempt=job_try,
                error=last_error,
            )
            await _mark_terminal_failure(
                factory,
                redis_client,
                integration=integration,
                workspace_id=workspace_id,
                defect_id=defect_id,
                error=last_error,
            )
            return {"sent": False, "error": last_error}
        log.info(
            "slack.job.retry",
            integration_id=integration_id,
            defect_id=defect_id,
            attempt=job_try,
            error=last_error,
        )
        # 重新抛出，让 ARQ 的机制带退避重试。ARQ 默认的指数
        # 时间表与 ``BACKOFF_SECONDS`` 一致，因为
        # worker 配置（见 ``WorkerSettings.functions``）给
        # ``send_slack_notification`` 接的是自定义退避。我们刻意
        # 不在这里用 ``Retry(defer=...)``，因为它会重置
        # ``job_try``，使终态尝试判定不可靠。
        raise


def _build_defect_event(defect: Defect) -> DefectEvent:
    """把 ORM 的 :class:`Defect` 行投影为适配器侧 DTO。"""
    return DefectEvent(
        defect_id=defect.id,
        defect_public_id=defect.public_id,
        title=defect.title,
        severity=defect.severity,
        diagnosis_kind=defect.agent_diagnosis_kind,
        workspace_id=defect.workspace_id,
        run_id=defect.run_id,
        test_case_public_id=None,  # 在 API 层做 join；不存在 Defect 上
        divine_base_url=None,  # 调用适配器时从 Integration.config 填充
    )


def _decrypt_secrets(integration: Integration) -> dict[str, Any]:
    """把已由 AES-GCM 解密好的密钥 JSON 字符串解析为 dict。

    ``Integration.secrets_encrypted`` 由 ``EncryptedBytes``
    SQLAlchemy 列以明文 JSON ``str`` 的形式暴露（该列在写入时
    透明加密、加载时透明解密）。我们在这里反序列化，使适配器
    拿到的是带类型的 dict 而不是原始二进制块。
    """
    raw = integration.secrets_encrypted
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if isinstance(parsed, dict):
        # JSON dict 的键永远是 str；这里需要 ``cast``，因为 mypy 无法
        # 把加载出来的 JSON 收窄为带类型的 dict。
        return cast("dict[str, Any]", parsed)
    return {}


async def _mark_terminal_failure(
    factory: object,
    redis_client: object,
    *,
    integration: Integration | None,
    workspace_id: str | None,
    defect_id: str,
    error: str,
) -> None:
    """把集成翻为 ``status=error``，广播 WS，写审计行。

    尽力而为：任何 DB / Redis 故障都会被吞掉，使写坏的终态
    处理器不会陷入循环。下一次发送成功（或运维操作）会
    把状态翻回来。
    """
    if not callable(factory) or integration is None:
        return
    try:
        async with factory() as session:
            from divine_db.audit import write_audit

            integration.status = "error"
            session.add(integration)
            if workspace_id is not None:
                await write_audit(
                    session,
                    workspace_id=workspace_id,
                    user_id=None,
                    action="integration.send_slack_notification.failed",
                    resource_type="integration",
                    resource_id=integration.id,
                    metadata={"defect_id": defect_id, "error": error},
                )
            await session.commit()
    except Exception as exc:
        log.warning(
            "slack.job.terminal_persist_skip",
            integration_id=integration.id,
            reason=str(exc),
        )

    if workspace_id is None:
        return
    try:
        payload = json.dumps(
            {
                "event": "integration.error",
                "data": {
                    "integrationId": integration.id,
                    "kind": IntegrationKind.SLACK.value,
                    "defectId": defect_id,
                    "error": error,
                },
            }
        )
        publish = getattr(redis_client, "publish", None)
        if callable(publish):
            await publish(f"workspace:{workspace_id}", payload)
    except Exception as exc:
        log.warning(
            "slack.job.terminal_broadcast_skip",
            integration_id=integration.id,
            reason=str(exc),
        )
