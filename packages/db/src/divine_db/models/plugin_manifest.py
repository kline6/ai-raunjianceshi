"""PluginManifest ORM 模型（M9-4）。

存储社区 / 官方插件的描述符，供市场页面使用。
行由迁移（官方插件）播种，社区贡献者也可通过
``POST /api/v1/plugins/marketplace`` 提交。

"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from divine_db.base import Base
from divine_db.ids import new_id


class PluginManifest(Base):
    """某个 Divine 插件的市场条目。

    ``plugin_type`` 取值：
    * ``mcp_provider``       —— 自定义 MCP 服务器
    * ``reporter``           —— 测试结果报告器（XRay、qTest 等）
    * ``integration_adapter`` —— 问题跟踪 / 项目管理工具适配器（Asana、ClickUp 等）
    * ``agent``              —— 自定义 agent 图 / 行为

    """

    __tablename__ = "plugin_manifests"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    # 插件类型："mcp_provider" | "reporter" | "integration_adapter" | "agent"
    plugin_type: Mapped[str] = mapped_column(String(40), nullable=False)
    author: Mapped[str | None] = mapped_column(String(200), nullable=True)
    homepage_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # 例如 "pip install divine-xray-reporter"
    install_command: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_official: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_community: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default="now()"
    )

    __table_args__ = (
        Index("ix_plugin_manifests_plugin_type", "plugin_type"),
        UniqueConstraint("name", name="uq_plugin_manifests_name"),
    )
