"""WebhookDispatchAttempt —— 出站集成调用的持久重试账本。

支撑 M4-31 的 :class:`~divine_api.services.webhook_retry_queue.WebhookRetryQueue`。
每一次发往外部跟踪 / 通知系统（Jira / Linear / GitHub /
Slack / GitLab）的调用都在派发前记录在此，于是瞬时 5xx 不会丢
payload。一行 = 一次逻辑派发（按 ``idempotency_key`` 去重）；
``attempt_n`` 记录 ARQ 任务已尝试的次数。

生命周期（``status``）：

* ``pending`` —— 已入队，尚未尝试（或处于重试之间）。
* ``succeeded`` —— 适配器接受了 payload；终态。
* ``failed`` —— 瞬时错误，已设 ``next_retry_at``，将会重试。
* ``dead_letter`` —— 耗尽 ``MAX_ATTEMPTS``（7）；集成翻转为
  ``status=error`` 并在 UI 中暴露；终态。

``payload_json`` 列存已渲染好的请求体，于是重试 worker 完全自包含 ——
它绝不会从可变的领域行（两次尝试之间可能已改变）重新推导 payload。密钥
**不**存在这里；worker 在派发时从集成行解析它们。

"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.types import PortableJSON


class WebhookDispatchAttempt(Base, TimestampMixin):
    __tablename__ = "webhook_dispatch_attempts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    integration_id: Mapped[str] = mapped_column(
        ForeignKey("integrations.id", ondelete="CASCADE"), nullable=False
    )
    # 调用方提供的去重键。相同键的两次入队折叠为一行
    #（INSERT ... ON CONFLICT DO NOTHING），于是双触发不会让上游
    # 效果翻倍。经下方唯一约束按集成作用域生效。
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    # worker 派发的逻辑操作，例如 ``file_external_issue`` /
    # ``send_notification`` / ``sync_status``。worker 把它映射到适配器
    # 方法；保持自由文本，于是新增操作不需要迁移。
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, default=dict, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    attempt_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("integration_id", "idempotency_key", name="webhook_dedup"),
        Index("ix_webhook_dispatch_attempts_status", "status"),
        Index(
            "ix_webhook_dispatch_attempts_next_retry_at",
            "next_retry_at",
            postgresql_where=func.coalesce(status == "failed", False),
        ),
    )
