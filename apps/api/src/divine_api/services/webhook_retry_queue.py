"""WebhookRetryQueue——出站调用的持久化、幂等、退避重试（M4-31）。

每次对外部集成的出站调用（Jira / Linear / GitHub / Slack /
GitLab）都经由本队列，而不是就地发出。队列会：

* 在派发**之前**把渲染好的载荷持久化到 ``webhook_dispatch_attempts``，
  因而进程崩溃 / 5xx 绝不会丢失它。
* 按 ``(integration_id, idempotency_key)`` 去重——重复触发会收敛为
  一次上游效果（``INSERT ... ON CONFLICT DO NOTHING``）。
* 以指数退避重试（:data:`BACKOFF_SECONDS`，上限
  :data:`MAX_ATTEMPTS`）。
* 预算耗尽后进入死信：把集成的 ``status`` 翻成 ``error``
  以便界面暴露它，并停止重试。

派发本身运行在 ``dispatch_webhook`` ARQ 任务里
（:mod:`divine_runner.jobs.dispatch_webhook`）——本模块负责入队与
台账记账；执行器负责实际网络调用。这样拆分使
退避排程 + 幂等规则集中在一处可 import 的位置，供 API
（入队侧）与执行器（派发侧）共同读取。
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Final, Protocol

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from divine_db.models.webhook_dispatch import WebhookDispatchAttempt

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

# 指数退避排程，以 0 基的已完成尝试次数为索引。
# 第 ``n`` 次尝试（1 基）失败后，下一次派发推迟
# ``BACKOFF_SECONDS[n - 1]`` 秒。七项 == :data:`MAX_ATTEMPTS`。
# 规格（ROADMAP M4-31）：1s、5s、30s、5m、1h、6h、24h。
BACKOFF_SECONDS: Final[tuple[int, ...]] = (1, 5, 30, 300, 3600, 21600, 86400)
MAX_ATTEMPTS: Final[int] = 7

DISPATCH_QUEUE: Final[str] = "divine:runs"


class _ArqEnqueueCapable(Protocol):
    """队列所需的 :class:`arq.connections.ArqRedis` 子集。"""

    async def enqueue_job(self, name: str, *args: object, **kwargs: object) -> object: ...


def _hash_payload(payload: dict[str, object]) -> str:
    """规范化载荷的稳定 SHA-256（去重 + 防篡改）。"""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def backoff_for(attempt_n: int) -> int:
    """第 ``attempt_n`` 次（1 基）失败后，推迟*下一次*派发的秒数。

        钳到最后一个桶，使偏移一位也不会抛错。
    """
    idx = max(0, min(attempt_n - 1, len(BACKOFF_SECONDS) - 1))
    return BACKOFF_SECONDS[idx]


class WebhookRetryQueue:
    """持久化 webhook 重试管道的入队侧。

        除 ARQ 连接池句柄外无状态；可每请求构造。
    """

    def __init__(self, arq_pool: _ArqEnqueueCapable | None) -> None:
        self._arq = arq_pool

    async def enqueue(
        self,
        session: AsyncSession,
        *,
        workspace_id: str,
        integration_id: str,
        operation: str,
        payload: dict[str, object],
        idempotency_key: str,
    ) -> WebhookDispatchAttempt:
        """持久化一条派发行（幂等）并给 worker 入队。

                返回台账行。若 ``(integration_id, idempotency_key)``
                已存在，则返回既有行且**不**再入队新的 ARQ 任务——
                先前那次派发已在飞行中或已终结。

                外层事务由调用方负责；本方法只 flush，
                不 commit，故该行参与调用方的工作单元。
                ARQ 入队属尽力而为，在 flush 之后发生。
        """
        payload_hash = _hash_payload(payload)
        stmt = (
            pg_insert(WebhookDispatchAttempt)
            .values(
                workspace_id=workspace_id,
                integration_id=integration_id,
                idempotency_key=idempotency_key,
                operation=operation,
                payload_json=payload,
                payload_hash=payload_hash,
                status="pending",
                attempt_n=0,
            )
            .on_conflict_do_nothing(constraint="webhook_dedup")
            .returning(WebhookDispatchAttempt.id)
        )
        result = await session.execute(stmt)
        inserted_id = result.scalar_one_or_none()

        if inserted_id is None:
            # 去重命中——返回既有的行，不重新入队。
            existing = await session.scalar(
                select(WebhookDispatchAttempt).where(
                    WebhookDispatchAttempt.integration_id == integration_id,
                    WebhookDispatchAttempt.idempotency_key == idempotency_key,
                )
            )
            assert existing is not None  # 冲突之后唯一行必须存在
            return existing

        row = await session.get(WebhookDispatchAttempt, inserted_id)
        assert row is not None
        await session.flush()

        if self._arq is not None:
            await self._arq.enqueue_job("dispatch_webhook", row.id, _queue_name=DISPATCH_QUEUE)
        return row
