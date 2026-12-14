"""集成请求 + 响应 DTO（docs/API.md §3.9）——密钥始终脱敏。

完整的加密密钥**绝不**被序列化。``SecretsHint`` 只携带
``redacted=True`` 标记与 ``hint``（解密后密钥的最后 4 位），
与 API.md §3.9 中的 ``{"redacted": true, "hint": "...last4"}`` 一致。未配置密钥时
``secrets`` 为 ``null``。

M1d-19 增加写入接口面：

* :class:`IntegrationCreate` / :class:`IntegrationUpdate`——请求体。
* :class:`IntegrationRead`——写入路径响应（与
  :class:`IntegrationDetail` 同形，但单独声明使路由签名更清晰）。
* :class:`ConnectionTestResponse`——``POST /integrations/:id/test``
  与两个保存前的 ``test-connection`` 端点的返回形状。对应
  :class:`divine_api.integrations.base.ConnectionTestResult`，但便于 JSON 序列化。
* :class:`SyncResult`——``POST /integrations/:id/sync`` 的返回形状。
* :class:`JiraTestConnectionRequest` / :class:`GitHubTestConnectionRequest`——
  保存前的凭证载荷。它们从不被持久化；路由会临时起一个
  适配器、调用 ``test_connection``、然后丢弃。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from divine_shared.domain.enums import IntegrationKind


class SecretsHint(BaseModel):
    """脱敏的密钥标记 + 后 4 位提示（绝不返回完整密钥）。"""

    redacted: bool = True
    hint: str | None = None


class IntegrationListItem(BaseModel):
    """``GET /integrations`` 的列表行（config 可见，无密钥材料）。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    kind: IntegrationKind
    name: str
    status: str
    has_secrets: bool
    last_synced_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class IntegrationDetail(IntegrationListItem):
    """详情——增加可见的 ``config`` 与脱敏的 ``secrets`` 块。"""

    config: dict[str, Any]
    secrets: SecretsHint | None = None


class IntegrationRead(IntegrationListItem):
    """写入路径响应：``config`` 可见，但密钥保持不透明。

    刻意让 ``model_config`` **不**增加 ``secrets`` 字段——前端唯一能感知密钥存在的线索是
    ``has_secrets: bool``。允许暴露 ``config`` 字段，是因为集成配置（``Jira url``、
    ``Slack channel name``）属于非敏感元数据；AES-GCM 加密块只存在于
    数据库列中。见 ``docs/API.md §3.9``。
    """

    config: dict[str, Any]


class IntegrationCreate(BaseModel):
    """``POST /integrations`` 请求体。

    ``secrets`` 是任意 JSON 对象，由按类型区分的适配器消费
    （如 Slack：``{"webhook_url": "..."}``，Jira：``{"jira_token": "..."}``）。
    服务层在 INSERT 之前经 ``packages/core/crypto`` 对其做 AES-GCM 加密。
    ``status`` 默认 ``active`` 并由服务层设置——若允许从线上传入，
    管理员就可能强制设成已完成旁路的状态。
    """

    model_config = ConfigDict(extra="forbid")

    kind: IntegrationKind
    name: str = Field(min_length=1, max_length=120)
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Adapter-specific secret material (e.g. Slack webhook_url, Jira "
            "token). Encrypted at rest via AES-GCM; never echoed back."
        ),
    )


class IntegrationUpdate(BaseModel):
    """``PATCH /integrations/:id`` 请求体——部分更新。

    ``secrets`` 语义：

    * body 中缺省 → 保留现有加密 blob 原样不动。
    * 出现但为空 dict → **清除**现有 blob（该集成变成
      无密钥；``has_secrets`` 翻为 False）。
    * 出现且带键 → 在重新加密前与现有解密 dict **合并**
      （前端不必知道每一个密钥键）。提交的键覆盖，
      未提交的键保留原值。
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    config: dict[str, Any] | None = None
    secrets: dict[str, Any] | None = None
    status: str | None = Field(default=None, max_length=32)


class ConnectionTestResponse(BaseModel):
    """``/test`` 与保存前 ``test-connection`` 端点的 JSON 响应。

    与 :class:`divine_api.integrations.base.ConnectionTestResult` 一一对应，
    使前端能为保存前与保存后两条流程渲染同一套 UI。成功时
    ``ok=True``，``account_id``/``display_name`` 描述适配器认证成谁。失败时
    ``ok=False``，``error`` 携带前端就地渲染的人类可读字符串。
    """

    model_config = ConfigDict(extra="forbid")

    ok: bool
    account_id: str | None = None
    display_name: str | None = None
    error: str | None = None


class SyncConflict(BaseModel):
    """:class:`SyncResult.conflicts` 中的一项——本地状态与远端不一致。

    暴露缺陷公开 id 与本地 / 远端 DefectStatus 字符串，
    使前端渲染出清晰的「外部系统说是 X，但 Divine 说是 Y」提示。
    """

    defect_public_id: str
    local_status: str
    remote_status: str
    external_id: str


class SyncResult(BaseModel):
    """``POST /integrations/:id/sync`` 的响应。

    ``synced`` 统计因匹配远端系统而更新了 ``status`` 的缺陷数。
    ``conflicts`` 列出远端状态无法在不覆盖人工改动的前提下应用的
    缺陷（例如本地 CLOSED、远端 OPEN → 同步尊重人工覆盖）。
    ``skipped`` 统计因已处于终态而被忽略的缺陷数。
    """

    model_config = ConfigDict(extra="forbid")

    synced: int = 0
    skipped: int = 0
    conflicts: list[SyncConflict] = Field(default_factory=list)


class JiraTestConnectionRequest(BaseModel):
    """``POST /integrations/jira/test-connection`` 的保存前凭证载荷。

    不持久化任何行；路由用这些凭证临时起一个 ``jirac-mcp`` 适配器，
    调用 ``test_connection``（``GET /rest/api/3/myself``），
    然后丢弃该进程。``jira_auth_type`` 在云端 OAuth 令牌
    （``cloud_token``）与 PAT（``pat``）之间选择。M1d 只交付 PAT——
    OAuth 流程推迟到 v1.x。
    """

    model_config = ConfigDict(extra="forbid")

    jira_url: str = Field(min_length=1)
    jira_email: str = Field(min_length=1)
    jira_token: str = Field(min_length=1)
    jira_auth_type: Literal["cloud_token", "pat"] = "cloud_token"


class GitHubTestConnectionRequest(BaseModel):
    """``POST /integrations/github/test-connection`` 的保存前凭证载荷。

    不持久化任何行。``private_key_pem`` 绝不被记录日志，也不由该端点
    存储（按 ``docs/API.md §3.9``）。路由会临时起一个
    ``github-mcp-server`` 进程，派生安装令牌，调用一个
    轻量的 whoami / list-repos 工具，然后丢弃。
    """

    model_config = ConfigDict(extra="forbid")

    app_installation_id: str = Field(min_length=1)
    private_key_pem: str = Field(min_length=1)
