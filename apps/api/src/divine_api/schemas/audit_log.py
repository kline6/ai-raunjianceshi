"""审计日志响应 DTO（M1d-27——docs/API.md §146-158）。

``AuditLogRead`` 是 ``GET /audit-logs`` 返回的按行形状。
元数据 JSONB 以 ``details`` 原样暴露，以匹配文档记载的
响应信封。``user_email`` 是尽力而为：通过 left-join 到 ``users``
解析；审计行由系统行为者写入或用户已被删除时为 ``None``。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AuditLogRead(BaseModel):
    """工作区审计轨迹中的一行审计（``GET /audit-logs`` 条目）。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: str
    workspace_id: str = Field(alias="workspaceId")
    user_id: str | None = Field(default=None, alias="userId")
    user_email: str | None = Field(default=None, alias="userEmail")
    action: str
    resource_type: str = Field(alias="resourceType")
    resource_id: str | None = Field(default=None, alias="resourceId")
    details: dict[str, Any] | None = None
    created_at: datetime = Field(alias="createdAt")


class AuditLogsResponse(BaseModel):
    """``GET /audit-logs`` 的游标分页信封。

    ``next_cursor`` 是编码 ``(created_at, id)`` 的不透明 base64 令牌；为
    ``None`` 时表示调用者已到达工作区审计日志的头部。线上键保持
    snake_case 以匹配 ``docs/API.md``（§179）中的示例信封——
    按行的键经别名是 camelCase，只有信封的键
    严格遵循规格。
    """

    model_config = ConfigDict(populate_by_name=True)

    items: list[AuditLogRead] = Field(default_factory=list)
    next_cursor: str | None = None
