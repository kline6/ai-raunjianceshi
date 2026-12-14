"""McpProvider —— 按工作区的 MCP 服务器注册表（docs/DATA_MODEL.md §4.3）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column
from divine_core.crypto import EncryptedBytes
from divine_shared.domain.enums import McpTransport

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.types import PortableJSON


class McpProvider(Base, TimestampMixin):
    __tablename__ = "mcp_providers"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # 内置/全局服务商为 NULL；用户注册的指向工作区
    workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # 传输方式：browser-use | playwright | api | postgres | kubernetes | graphql | grpc |
    # appium | mongo | mysql | custom
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(1024), nullable=False)
    transport: Mapped[McpTransport] = mapped_column(
        SAEnum(
            McpTransport,
            name="mcp_transport",
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
    )
    config_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, default=dict, nullable=False)
    secrets_json_encrypted: Mapped[str | None] = mapped_column(EncryptedBytes)
    # 例如 {"BE_REST": true} → 把 target_kind BE_REST 自动路由到该服务商
    is_default_for_target: Mapped[dict[str, Any]] = mapped_column(
        PortableJSON, default=dict, nullable=False
    )

    # M1d：按 MCP_PLUGINS §13 的来源 / 版本固定信息。全部可空；
    # 解析器按传输方式写入其中可用的那个：
    # stdio → command_pin（git-stdio 传输可额外带 git_ref）；
    # docker/image → image_pin；SSE/WS → 握手得到的 version_pin。
    command_pin: Mapped[str | None] = mapped_column(String(200))
    image_pin: Mapped[str | None] = mapped_column(String(200))
    version_pin: Mapped[str | None] = mapped_column(String(100))
    git_ref: Mapped[str | None] = mapped_column(String(100))

    health_status: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    last_health_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # false = 已注册但不参与路由（例如集成连接前的内置 jirac-mcp）
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    # 注意：Postgres 在唯一索引中把 NULL 视为互不相同，所以此
    # 约束对内置服务商（workspace_id IS NULL）不会冲突。
    # 若以后需要内置名称唯一，应通过部分唯一索引
    # `(name) WHERE workspace_id IS NULL` 强制。
    __table_args__ = (
        Index("ix_mcp_providers_workspace_kind", "workspace_id", "kind"),
        UniqueConstraint("workspace_id", "name", name="uq_mcp_providers_workspace_name"),
    )
