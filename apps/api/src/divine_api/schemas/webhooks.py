"""入站 webhook 载荷模型（M1d-16 GitHub + M1d-17 GitLab + M1d-18 Jira）。

这些模型有意**宽松**：外部系统自由塑造其载荷，
我们只关心判别字段，用来（a）触发一次门禁执行，
（b）把该执行 / 同步归因回某个提交 / 分支 / MR /
PR / Jira issue。我们不读的字段通过
``model_config["extra"] = "allow"`` 接受，使新的服务商字段安静落地
而不是抛 422。

GitLab 载荷形状遵循
https://docs.gitlab.com/ee/user/project/integrations/webhook_events.html 的公开 webhook 文档。
GitHub 载荷形状遵循 https://docs.github.com/en/webhooks/webhook-events-and-payloads ——
同样适用 ``extra="allow"`` 策略；我们只校验接收方真正据以分支的判别
字段（``ref``、``after``、``action``、
``head.sha``、``head.ref``、``repository.full_name``）。
Jira ``issue_updated`` 载荷形状遵循
https://developer.atlassian.com/cloud/jira/platform/webhooks/。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# GitLab —— 推送 Hook
# ---------------------------------------------------------------------------


class GitlabCommit(BaseModel):
    """Push Hook 的 ``commits`` 数组中的一项。

        ``id`` 是完整 SHA。其他字段被接受但接收方不消费——
        它们列在这里是给下游消费者（缺陷填写器、自动驾驶）的提示，
        这些消费者可能从审计日志重建载荷。
    """

    model_config = ConfigDict(extra="allow")

    id: str
    message: str | None = None
    timestamp: str | None = None
    url: str | None = None


class GitlabProjectRef(BaseModel):
    """每个 GitLab webhook 载荷中内嵌的 ``project`` 子对象。"""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: int
    path_with_namespace: str | None = Field(default=None, alias="path_with_namespace")
    web_url: str | None = Field(default=None, alias="web_url")


class GitlabPushPayload(BaseModel):
    """``Push Hook`` 请求体。"""

    model_config = ConfigDict(extra="allow")

    object_kind: str
    ref: str | None = None
    before: str | None = None
    after: str | None = None
    project_id: int | None = None
    project: GitlabProjectRef | None = None
    commits: list[GitlabCommit] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# GitLab —— 合并请求 Hook
# ---------------------------------------------------------------------------


class GitlabMergeRequestAttributes(BaseModel):
    """``Merge Request Hook`` 载荷的 ``object_attributes`` 块。"""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    iid: int | None = None
    action: str | None = None
    source_branch: str | None = Field(default=None, alias="source_branch")
    target_branch: str | None = Field(default=None, alias="target_branch")
    last_commit: dict[str, object] | None = Field(default=None, alias="last_commit")


class GitlabMergeRequestPayload(BaseModel):
    """``Merge Request Hook`` 请求体。"""

    model_config = ConfigDict(extra="allow")

    object_kind: str
    project: GitlabProjectRef | None = None
    object_attributes: GitlabMergeRequestAttributes


# ---------------------------------------------------------------------------
# GitHub —— Push 事件
# ---------------------------------------------------------------------------


class GithubRepositoryRef(BaseModel):
    """每个 GitHub webhook 载荷中内嵌的 ``repository`` 块。"""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: int | None = None
    full_name: str | None = Field(default=None, alias="full_name")
    name: str | None = None


class GithubPushPayload(BaseModel):
    """GitHub ``push`` 事件请求体。

        GitHub 每次分支更新发送一个 push 载荷；``after`` 是新的端点
        SHA（删除分支时为 ``"0" * 40``——删除事件我们不入队执行，
        它们以 ``deleted: true`` 出现，由接收方自行检查）。
    """

    model_config = ConfigDict(extra="allow")

    ref: str | None = None
    before: str | None = None
    after: str | None = None
    deleted: bool | None = None
    repository: GithubRepositoryRef | None = None


# ---------------------------------------------------------------------------
# GitHub —— Pull Request 事件
# ---------------------------------------------------------------------------


class GithubPullRequestHead(BaseModel):
    """``pull_request.head`` 块（PR 的源侧）。"""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    sha: str | None = None
    ref: str | None = None


class GithubPullRequest(BaseModel):
    """``pull_request`` 块——仅接收方消费的字段。"""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    number: int | None = None
    head: GithubPullRequestHead | None = None


class GithubPullRequestPayload(BaseModel):
    """GitHub ``pull_request`` 事件请求体。"""

    model_config = ConfigDict(extra="allow")

    action: str | None = None
    number: int | None = None
    pull_request: GithubPullRequest | None = None
    repository: GithubRepositoryRef | None = None


# ---------------------------------------------------------------------------
# Jira —— issue_updated
# ---------------------------------------------------------------------------


class JiraStatusBlock(BaseModel):
    """Jira issue 上的 ``fields.status`` 子对象。"""

    model_config = ConfigDict(extra="allow")

    name: str | None = None


class JiraIssueFields(BaseModel):
    """Jira issue 的 ``fields`` 块。"""

    model_config = ConfigDict(extra="allow")

    status: JiraStatusBlock | None = None


class JiraIssue(BaseModel):
    """Jira webhook 载荷的 ``issue`` 块。"""

    model_config = ConfigDict(extra="allow")

    key: str
    id: str | None = None
    fields: JiraIssueFields | None = None


class JiraChangelogItem(BaseModel):
    """``changelog.items`` 数组中的一项。

        Jira 为触发该次更新的每个变更字段各发一项；
        接收方只看 ``field == "status"`` 的项，以确认该事件
        确实关于一次状态流转（而非标题编辑、标签
        变更等）。
    """

    model_config = ConfigDict(extra="allow")

    field: str | None = None
    fromString: str | None = None
    toString: str | None = None


class JiraChangelog(BaseModel):
    """Jira webhook 载荷的 ``changelog`` 块。"""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    items: list[JiraChangelogItem] = Field(default_factory=list)


class JiraIssueUpdatedPayload(BaseModel):
    """顶层 ``jira:issue_updated`` 请求体。"""

    model_config = ConfigDict(extra="allow")

    webhookEvent: str
    issue: JiraIssue
    changelog: JiraChangelog | None = None


# ---------------------------------------------------------------------------
# 接收方响应形状
# ---------------------------------------------------------------------------


class WebhookEnqueuedResponse(BaseModel):
    """webhook 成功入队一次门禁执行时的 202 响应。"""

    model_config = ConfigDict(populate_by_name=True)

    run_id: str = Field(serialization_alias="runId")
    public_id: str = Field(serialization_alias="publicId")
    status_url: str = Field(serialization_alias="statusUrl")


class WebhookPingResponse(BaseModel):
    """对 GitHub ``ping`` 事件的 200 响应。

        GitHub 在 hook 首次注册时发送 ``ping``；返回
        ``{pong: true}`` 符合 GitHub 文档中的预期，并能放行
        hook 配置界面「最近投递」的冒烟检查。
    """

    pong: bool = True


class JiraSyncedResponse(BaseModel):
    """Jira webhook 成功同步一次缺陷状态时的 202 响应。"""

    model_config = ConfigDict(populate_by_name=True)

    defect_id: str = Field(serialization_alias="defectId")
    from_status: str = Field(serialization_alias="fromStatus")
    to_status: str = Field(serialization_alias="toStatus")


class WebhookIgnoredResponse(BaseModel):
    """接收方有意丢弃该事件时的 200 响应。

        ``reason`` 是稳定的机器可读字符串，使仪表盘与 CI 插件
        可直接据以分支，而无需解析自由文本。已知原因：

        * ``duplicate`` —— TTL 窗口内命中 Redis SETNX 去重。
        * ``no_gating_suite`` —— 该项目既未配置 ``gating_suite_id``，也没有任何带
          ``smoke`` 标签的用例（Q4 默认行为）。
        * ``unsupported_event`` —— 该 webhook 事件类型不是接收方会处理的。
        * ``unsupported_action`` —— 不触发执行的 Merge Request / PR 动作。
        * ``branch_deleted`` —— 带 ``deleted=true`` 的 GitHub push。
        * ``unknown_issue`` —— 没有本地缺陷携带该入站 issue key。
        * ``unmappable_status`` —— 适配器的状态映射对外部状态名返回 ``None``。
        * ``no_status_change`` —— 映射后的状态已与本地缺陷状态一致
          （幂等重放）。
    """

    ignored: bool = True
    reason: str
