"""认证 + 工作区响应 DTO（docs/API.md §3.1）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field
from divine_shared.domain.enums import Role


class UserPublic(BaseModel):
    """已认证用户，可安全上线（不含口令哈希）。"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str
    avatar_url: str | None = None


class WorkspacePublic(BaseModel):
    """列表中使用、并作为成员关系内嵌对象的工作区摘要。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    name: str
    region: str
    created_at: datetime
    updated_at: datetime


class MembershipPublic(BaseModel):
    """用户在某工作区中的成员关系，内嵌该工作区。"""

    workspace_id: str
    role: Role
    workspace: WorkspacePublic


class MeResponse(BaseModel):
    """``GET /auth/me``——当前用户及其所属的全部工作区。"""

    id: uuid.UUID
    email: str
    name: str
    avatar_url: str | None = None
    # M1e：暴露出来，使 Web 应用能在管理员重置后强制改密
    # （``must_change_password``），并为超管（管理员 → 用户）界面
    # 提供门禁（``is_superuser``）。两者都直接读自 ``users`` 行。
    must_change_password: bool = False
    is_superuser: bool = False
    memberships: list[MembershipPublic]


class WorkspaceDetail(WorkspacePublic):
    """``GET /workspaces/:id``——设置页「常规」标签会消费这些额外字段。"""

    model_config = ConfigDict(from_attributes=True)

    description: str | None = None
    mcp_routing_overrides: dict[str, Any] = Field(default_factory=dict)


class WorkspaceMemberPublic(BaseModel):
    """``GET /workspaces/:id/members`` 的一行。"""

    user_id: uuid.UUID
    email: str
    name: str
    role: Role
    joined_at: datetime


# ---------------------------------------------------------------------------
# 创建 DTO——首个工作区引导（吃狗粮阻塞项 #1）
# ---------------------------------------------------------------------------


class WorkspaceCreate(BaseModel):
    """``POST /workspaces`` 请求体——引导一个工作区；调用方成为 OWNER。

    ``slug`` 可选：缺省时从 ``name`` 推导（kebab-case，
    冲突时重试一次加 ``-2``）。工作区 slug 全局唯一，因此
    第二次冲突会暴露 409 ``DUPLICATE_WORKSPACE_SLUG``。
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    slug: str | None = Field(default=None, min_length=1, max_length=64)
    region: str | None = Field(default=None, min_length=1, max_length=32)


# ---------------------------------------------------------------------------
# M1d-28 写入 DTO
# ---------------------------------------------------------------------------


class WorkspaceUpdate(BaseModel):
    """``PATCH /workspaces/:id`` 请求体——「常规」标签。

    ``slug`` 有意**不**提供：在项目 + 工作区模式中 slug 不可变
    （改动会让公开 URL、审计引用与缓存的 MCP 路由失去归属）。客户端 POST ``slug``
    会从路由拿到 400 ``IMMUTABLE_SLUG``——我们给出清晰的错误，
    而不是悄悄丢弃该字段，使有 bug 的客户端不会误以为
    slug 更新成功了。
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1024)
    mcp_routing_overrides: dict[str, str] | None = None


class WorkspaceMemberInvite(BaseModel):
    """``POST /workspaces/:id/members`` 请求体——按邮箱 + 角色邀请。"""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    role: Role


class WorkspaceMemberRoleUpdate(BaseModel):
    """``PATCH /workspaces/:id/members/:user_id`` 请求体。"""

    model_config = ConfigDict(extra="forbid")

    role: Role


class WorkspaceDeleteConfirm(BaseModel):
    """``DELETE /workspaces/:id`` 请求体——按 slug 打字确认的守卫。"""

    model_config = ConfigDict(extra="forbid")

    confirm_slug: str = Field(min_length=1)


class WorkspaceDeleteAccepted(BaseModel):
    """``DELETE /workspaces/:id`` 的 202 响应——清理是异步的。"""

    cleanup_job_id: str
    status: str = "QUEUED"


class WorkspaceExportAccepted(BaseModel):
    """``POST /workspaces/:id/export`` 的 202 响应——归档异步组装（M4-29）。"""

    export_job_id: str
    status: str = "QUEUED"


class WorkspaceExportStatus(BaseModel):
    """``GET /workspaces/:id/export/:job_id``——轮询结果，返回签名 URL。"""

    status: str  # queued | in_progress | ready | error | not_found
    download_url: str | None = None
    size_bytes: int | None = None
    error: str | None = None
