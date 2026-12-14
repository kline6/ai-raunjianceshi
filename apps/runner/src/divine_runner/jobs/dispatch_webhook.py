"""``dispatch_webhook`` ARQ 任务 —— 持久化重试的分派器（M4-31）。

:class:`~divine_api.services.webhook_retry_queue.WebhookRetryQueue`` 的分派侧。
它按 id 读取一行 ``webhook_dispatch_attempts`` 台账，经既有的集成适配器
执行外发调用，并把结果回写到该行。与 ``send_slack_notification``
（依赖 ARQ 内部重试）不同，本任务把重试状态显式地保存在 DB 里，
因此 UI 能呈现死信状态
（``integration.status = error``）。

结果 → 台账迁移：

* 成功 → ``status=succeeded``（终态）。
* 瞬时 :class:`AdapterError`（限流 / 超时 / 5xx）→ ``status=failed``，
  设置 ``next_retry_at``，并经 ``_defer_by`` 重新入队；除非尝试预算
  （:data:`MAX_ATTEMPTS`）已耗尽，此时 → 死信。
* :class:`AdapterAuthError`（凭证错误 → 重试无用）→ 立即进入死信。

进入死信会把集成翻为 ``status=error``，写一行审计，并
在 ``workspace:<id>`` 通道发出 ``integration.error`` WS 事件，使 Integrations
页面无需刷新即可显示故障状态。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import httpx
import structlog
from divine_api.integrations.base import (
    AdapterAuthError,
    AdapterError,
    DefectEvent,
    ExternalIssueInput,
)
from divine_api.integrations.registry import (
    AdapterNotRegistered,
    NotifierFactoryNotRegistered,
    adapter_registry,
    get_notifier_factory,
)
from divine_api.services.webhook_retry_queue import (
    DISPATCH_QUEUE,
    MAX_ATTEMPTS,
    backoff_for,
)
from divine_db.audit import write_audit
from divine_db.models.integration import Integration
from divine_db.models.webhook_dispatch import WebhookDispatchAttempt

if TYPE_CHECKING:
    from divine_shared.domain.enums import IntegrationKind

log = structlog.get_logger(__name__)


async def dispatch_webhook(ctx: dict[str, object], attempt_id: str) -> dict[str, object]:
    """分派一次已排队的 webhook 尝试；按结果记录并重排。"""
    factory = ctx.get("session_factory")
    redis_client = ctx.get("redis")
    arq_pool = ctx.get("arq_pool")
    if not callable(factory):
        return {"dispatched": False, "error": "RUNNER_CTX_INVALID:session_factory"}

    # 加载台账行 + 集成。先把需要的不可变字段抓出来，
    # 这样 HTTP 往返期间就不用一直持有 session。
    async with factory() as session:
        attempt = await session.get(WebhookDispatchAttempt, attempt_id)
        if attempt is None:
            return {"dispatched": False, "error": "ATTEMPT_NOT_FOUND"}
        if attempt.status in {"succeeded", "dead_letter"}:
            # 已是终态 —— 重复入队。直接 no-op。
            return {"dispatched": False, "error": f"ATTEMPT_TERMINAL:{attempt.status}"}

        integration = await session.get(Integration, attempt.integration_id)
        if integration is None:
            attempt.status = "dead_letter"
            attempt.last_error = "INTEGRATION_NOT_FOUND"
            await session.commit()
            return {"dispatched": False, "error": "INTEGRATION_NOT_FOUND"}

        attempt.attempt_n += 1
        this_attempt = attempt.attempt_n
        operation = attempt.operation
        payload = dict(attempt.payload_json)
        kind = integration.kind
        config: dict[str, Any] = dict(integration.config) if integration.config else {}
        secrets = _decrypt_secrets(integration)
        await session.commit()

    # 在 session 之外执行外发调用。
    try:
        await _dispatch(
            operation,
            kind=kind,
            integration=integration,
            config=config,
            secrets=secrets,
            payload=payload,
        )
    except AdapterAuthError as exc:
        await _dead_letter(factory, redis_client, attempt_id, integration, str(exc))
        return {"dispatched": False, "error": f"ADAPTER_AUTH_ERROR:{exc}"}
    except (AdapterError, NotifierFactoryNotRegistered, AdapterNotRegistered) as exc:
        if this_attempt >= MAX_ATTEMPTS:
            await _dead_letter(factory, redis_client, attempt_id, integration, str(exc))
            return {"dispatched": False, "error": f"EXHAUSTED:{exc}"}
        await _reschedule(factory, arq_pool, attempt_id, this_attempt, str(exc))
        return {"dispatched": False, "error": f"RETRY:{exc}", "attempt": this_attempt}

    # 成功。
    async with factory() as session:
        row = await session.get(WebhookDispatchAttempt, attempt_id)
        if row is not None:
            row.status = "succeeded"
            row.succeeded_at = datetime.now(UTC)
            row.last_error = None
            row.next_retry_at = None
        await session.commit()
    log.info(
        "webhook.dispatch.ok", attempt_id=attempt_id, operation=operation, attempt=this_attempt
    )
    return {"dispatched": True, "attempt": this_attempt}


async def _dispatch(
    operation: str,
    *,
    kind: IntegrationKind,
    integration: Integration,
    config: dict[str, Any],
    secrets: dict[str, Any],
    payload: dict[str, Any],
) -> None:
    """按 ``operation`` 路由到正确的适配器调用。失败时抛出异常。"""
    if operation == "send_notification":
        async with httpx.AsyncClient() as http_client:
            factory_callable = get_notifier_factory(kind)
            adapter = factory_callable(integration, http_client)
            event = DefectEvent.model_validate(payload)
            result = await adapter.send_notification(event, config=config, secrets=secrets)
        if not result.sent:
            raise AdapterError(result.error or "notifier returned sent=False")
        return

    if operation == "file_external_issue":
        tracker = adapter_registry.get(kind)
        body = ExternalIssueInput.model_validate(payload)
        await tracker.create_external_issue(body)
        return

    if operation == "sync_status":
        tracker = adapter_registry.get(kind)
        from divine_shared.domain.enums import DefectStatus

        external_key = str(payload["external_key"])
        new_status = DefectStatus(str(payload["new_status"]))
        await tracker.transition_status(external_key, new_status)
        return

    raise AdapterError(f"UNKNOWN_OPERATION:{operation}")


async def _reschedule(
    factory: object,
    arq_pool: object,
    attempt_id: str,
    attempt_n: int,
    error: str,
) -> None:
    """标记失败 + 设置 ``next_retry_at``，并按退避 defer 重新入队。"""
    delay = backoff_for(attempt_n)
    if not callable(factory):
        return
    async with factory() as session:
        row = await session.get(WebhookDispatchAttempt, attempt_id)
        if row is not None:
            row.status = "failed"
            row.last_error = error[:2000]
            row.next_retry_at = datetime.now(UTC) + timedelta(seconds=delay)
        await session.commit()
    enqueue = getattr(arq_pool, "enqueue_job", None)
    if callable(enqueue):
        try:
            await enqueue(
                "dispatch_webhook",
                attempt_id,
                _queue_name=DISPATCH_QUEUE,
                _defer_by=delay,
            )
        except Exception as exc:  # pragma: no cover —— 已记录日志，异常被吞掉
            log.warning("webhook.dispatch.reenqueue_skip", attempt_id=attempt_id, reason=str(exc))
    log.info("webhook.dispatch.retry", attempt_id=attempt_id, attempt=attempt_n, defer_s=delay)


async def _dead_letter(
    factory: object,
    redis_client: object,
    attempt_id: str,
    integration: Integration,
    error: str,
) -> None:
    """终态失败：标记死信，把集成翻为 error，写审计 + 发 WS 事件。"""
    if not callable(factory):
        return
    async with factory() as session:
        row = await session.get(WebhookDispatchAttempt, attempt_id)
        workspace_id: str | None = None
        if row is not None:
            row.status = "dead_letter"
            row.last_error = error[:2000]
            row.next_retry_at = None
            workspace_id = row.workspace_id
        live = await session.get(Integration, integration.id)
        if live is not None:
            live.status = "error"
        if workspace_id is not None:
            await write_audit(
                session,
                workspace_id=workspace_id,
                user_id=None,
                action="integration.webhook.dead_letter",
                resource_type="integration",
                resource_id=integration.id,
                metadata={"attempt_id": attempt_id, "error": error[:500]},
            )
        await session.commit()
    await _publish_integration_error(redis_client, integration)
    log.error("webhook.dispatch.dead_letter", attempt_id=attempt_id, integration_id=integration.id)


async def _publish_integration_error(redis_client: object, integration: Integration) -> None:
    """在工作区通道上尽力发出 ``integration.error`` WS 事件。"""
    publish = getattr(redis_client, "publish", None)
    if not callable(publish):
        return
    channel = f"workspace:{integration.workspace_id}"
    message = json.dumps(
        {
            "type": "integration.error",
            "integration_id": integration.id,
            "kind": integration.kind.value,
        }
    )
    try:
        await publish(channel, message)
    except Exception as exc:  # pragma: no cover —— 已记录日志，异常被吞掉
        log.warning("webhook.dispatch.ws_skip", integration_id=integration.id, reason=str(exc))


def _decrypt_secrets(integration: Integration) -> dict[str, Any]:
    """把 AES-GCM 解密后的密钥 JSON 字符串解析为 dict（与 slack 任务一致）。"""
    raw = integration.secrets_encrypted
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if isinstance(parsed, dict):
        return cast("dict[str, Any]", parsed)
    return {}
