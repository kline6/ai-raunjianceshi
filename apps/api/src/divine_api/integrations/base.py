"""缺陷跟踪系统集成适配器的 Protocol 与 DTO。

本模块定义后续 M1d PR（PR-12..15）中每个具体缺陷跟踪适配器（Jira / Linear / GitHub / Slack / …）的**契约面**。它刻意保持轻量，且不绑定任何具体的 HTTP / MCP 线格式：

* :class:`IssueTrackerAdapter`——``@runtime_checkable`` 的 :class:`typing.Protocol`，注册表保存它，契约测试对它做 ``isinstance(...)``。
* :class:`ExternalIssueInput`——``create_external_issue`` / ``update_external_issue`` 接受的 Pydantic v2 DTO。
* :class:`ExternalIssue`——适配器返回的 Pydantic v2 DTO，对应 ``external_issues`` 表列（见 ``docs/DATA_MODEL.md §3.7``）。
* :class:`ConnectionTestResult`——:func:`IssueTrackerAdapter.test_connection` 返回的 Pydantic v2 DTO，供前端集成页的「测试连接」按钮使用（M1d-25）。
* :class:`AdapterError`（及其子类）——所有适配器抛出的基类异常，使调用方（DefectAutoFiler、IntegrationService.sync_external）只需捕获一种类型即可转换成对外错误信封。
* :class:`StatusMap`——:class:`DefectStatus` 与外部状态名的双向映射，每个适配器在初始化时构建。工作区可覆盖 ``Integration.config['status_map']`` 中的默认值（见 ``docs/DATA_MODEL.md §3.8``）。

**M1d-11 范围：**仅 Protocol + DTO + 注册表。具体适配器在 PR-12（Jira / `jirac-mcp`）、PR-13（Linear / httpx GraphQL）、PR-14（GitHub / `github-mcp-server`）、PR-15（Slack / webhook）落地。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field
from divine_shared.domain.enums import DefectStatus, DiagnosisKind, IntegrationKind, Severity


class ExternalIssueInput(BaseModel):
    """与适配器无关的缺陷创建 / 更新请求体。

    字段对应 Divine 缺陷的标准形态（``docs/DATA_MODEL.md §3.7``），使适配器能由单一事实来源构造各自的线格式。``defect_id`` / ``run_id`` / ``test_case_public_id`` 让适配器在创建出的记录里嵌入 Divine 侧的回链（例如 URL、自定义字段），无需回查数据库。
    """

    model_config = ConfigDict(extra="forbid")

    defect_id: str = Field(description="Divine 内部缺陷 ID（cuid）。")
    title: str = Field(min_length=1, max_length=255)
    description: str = Field(default="")
    severity: Severity
    labels: list[str] = Field(default_factory=list)
    assignee_external_id: str | None = Field(
        default=None,
        description="外部系统的用户 ID（如 Jira accountId、GitHub login）。",
    )
    run_id: str | None = Field(
        default=None,
        description="触发该缺陷的 Divine 执行（反向引用）。",
    )
    test_case_public_id: str | None = Field(
        default=None,
        description="失败测试用例的公开 ID（反向引用）。",
    )


class ExternalIssue(BaseModel):
    """创建 / 更新 / 拉取之后适配器的响应。

    与 ``external_issues`` 表列一一对应（``provider``、``external_id``、``external_url``），外加从远端系统实时拉取的外部状态。``raw_payload`` 保留适配器的原始响应以便调试 / 重放；下游代码不得依赖其结构（它是适配器特有的）。
    """

    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(
        min_length=1, description="外部系统的 ID（如 Jira issue id、GitHub issue node id）。"
    )
    external_key: str = Field(
        min_length=1,
        description="人类可读的键（如 'PROJ-123'、'#456'）。缺失时回退到 external_id。",
    )
    external_url: str = Field(
        min_length=1, description="可在浏览器中打开的外部工单 URL。"
    )
    external_status: str = Field(
        description="外部系统的原始状态字符串（如 'In Progress'、'open'），经 StatusMap 转换为 DefectStatus。",
    )
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class ConnectionTestResult(BaseModel):
    """:meth:`IssueTrackerAdapter.test_connection` 的返回结构。

    成功时 ``ok=True``，可选的 ``account_id`` / ``display_name`` 表明该集成的认证身份（Jira 账号、GitHub bot 用户、Slack 工作区）。失败时 ``ok=False``，``error`` 承载前端就地渲染的可读消息；``account_id`` / ``display_name`` 保持 None。
    """

    model_config = ConfigDict(extra="forbid")

    ok: bool
    account_id: str | None = None
    display_name: str | None = None
    error: str | None = None


class StatusMap:
    """:class:`DefectStatus` 与外部状态名的双向查找。

    每个适配器在初始化时由 Python 侧默认值叠加 ``Integration.config['status_map']`` 中的按集成覆盖构建（见 ``docs/DATA_MODEL.md §3.8``）。外部侧查找不区分大小写，因为远端系统并不一致（"In Progress" / "in progress" / "InProgress"）。

    该映射**不必是双射**——多个外部状态可映射到同一个 :class:`DefectStatus`（例如 Jira 的 "Done" 与 "Resolved" 都 → :attr:`DefectStatus.RESOLVED`）。因此 ``defect_to_external`` 返回该 DefectStatus 的**规范**外部名称（适配器做状态流转时会用的那个）。
    """

    def __init__(self, mapping: dict[DefectStatus, str]) -> None:
        # 规范的正向映射（transition_status 用它挑选目标名称）。
        self._forward: dict[DefectStatus, str] = dict(mapping)
        # 反向映射以小写外部名称为键，使 "In Progress" 与
        # "in progress" 都能命中。实践中反向是多对一，
        # 但适配器只提供自己的规范正向映射，
        # 所以凡是已知的外部→DefectStatus 都按
        # 大小写折叠的键存下来。
        self._reverse: dict[str, DefectStatus] = {v.casefold(): k for k, v in mapping.items()}

    def defect_to_external(self, status: DefectStatus) -> str | None:
        """返回 :class:`DefectStatus` 对应的规范外部状态名，未映射则 None。"""
        return self._forward.get(status)

    def external_to_defect(self, external_status: str) -> DefectStatus | None:
        """返回远端状态名对应的 :class:`DefectStatus`（不区分大小写），未知则 None。"""
        return self._reverse.get(external_status.casefold())

    def register_alias(self, external_status: str, defect_status: DefectStatus) -> None:
        """在外部→DefectStatus 一侧追加单向别名。

        用于让映射认识额外的远端状态，同时不把它们变成规范正向名称（例如 Jira 的 "To Do" → OPEN，而规范正向目标仍是 "Open"）。
        """
        self._reverse[external_status.casefold()] = defect_status


class AdapterError(Exception):
    """所有适配器失败模式的基类异常。

    具体适配器必须抛 :class:`AdapterError` 或其下列子类——绝不抛裸 ``Exception`` / ``httpx.HTTPError`` / ``McpError``——这样调用点（``DefectAutoFiler.file_for_failed_step`` 与 ``IntegrationService.sync_external``）只需挂一个 ``except AdapterError``，就能转换成对外的 502 / `integration.error` WS 事件。
    """


class AdapterAuthError(AdapterError):
    """认证失败——令牌过期/被吊销、3LO 需重新授权、GitHub App 未安装。"""


class AdapterRateLimitError(AdapterError):
    """远端返回 429 / GraphQL `RATE_LIMITED`——ARQ 以指数退避重试。"""


class AdapterTimeoutError(AdapterError):
    """适配器超出其 `timeout=10s` 预算（httpx）或 MCP 的 `call_timeout_seconds`。"""


class AdapterRemoteError(AdapterError):
    """远端 4xx/5xx 中非认证 / 限流 / 超时的兜底分支。"""


@runtime_checkable
class IssueTrackerAdapter(Protocol):
    """每个具体缺陷跟踪适配器都要实现的契约。

    标记为 ``@runtime_checkable``，使契约测试（``apps/api/tests/test_adapter_registry.py``）能对注册表中的适配器做 ``isinstance(adapter, IssueTrackerAdapter)``，而无需各适配器显式继承 Protocol。这五个方法正是 Divine API 表面（M1d-9 sync-external、M1d-10 auto-filer、M1d-19 集成测试）实际调用的操作并集。

    ``kind`` 是注册表使用的判别字段；每个适配器都把它固定为 :mod:`divine_shared.domain.enums` 中 :class:`IntegrationKind` 的某个值。
    """

    kind: IntegrationKind

    async def test_connection(self) -> ConnectionTestResult:
        """往返调用远端 API，确认认证与可达性。

        实现方调用自己最便宜的已认证端点（Jira ``/myself``、Linear ``viewer`` 查询、GitHub ``/user``、Slack ``auth.test``）。任何失败都返回 ``ConnectionTestResult(ok=False, error=<message>)`` 而不抛异常——前端就地渲染该消息，M1d-19 接口也不会 500。
        """
        ...

    async def create_external_issue(self, body: ExternalIssueInput) -> ExternalIssue:
        """在远端系统创建缺陷，返回规范的 ExternalIssue。"""
        ...

    async def update_external_issue(
        self, external_key: str, body: ExternalIssueInput
    ) -> ExternalIssue:
        """按 ``external_key`` 修补缺陷，返回刷新后的 ExternalIssue。"""
        ...

    async def fetch_external_issue(self, external_key: str) -> ExternalIssue:
        """只读拉取 ``external_key`` 的实时外部状态。

        供 :meth:`divine_api.services.integration_service.IntegrationService.sync_external` 在不改动远端的前提下重新取状态。适配器用其 API 最便宜的只读调用实现（Jira ``GET /issue/:key``、Linear ``issue(id:)`` 查询、GitHub ``GET /repos/:o/:r/issues/:n``）。失败时抛 :class:`AdapterError`（或其子类），使同步循环可以 ``except AdapterError`` 后继续处理下一个缺陷，而不是中止整轮。
        """
        ...

    async def transition_status(self, external_key: str, new_status: DefectStatus) -> None:
        """把缺陷移动到映射为 ``new_status`` 的工作流状态。

        适配器先用 :class:`StatusMap` 的正向映射解析目标外部状态，再调用相应的流转原语（Jira transitions 列表、Linear state mutation、GitHub state 字段）。失败时抛 :class:`AdapterError`（或其子类）；调用方转换成 ``integration.error`` WS 事件。
        """
        ...

    def map_external_status_to_defect_status(self, external_status: str) -> DefectStatus | None:
        """把远端状态名（例如 webhook 载荷里的）翻译成 :class:`DefectStatus`。

        未知 / 未映射的状态返回 ``None``；webhook 接收端把这当作「空操作，记一条日志」，而不是 500。
        """
        ...


# ---------------------------------------------------------------------------
# 通知器接口面（M1d-15——Slack 适配器）
# ---------------------------------------------------------------------------
#
# Slack 是通知器而非缺陷跟踪系统——它没有「创建缺陷
# / 流转状态」的概念。用独立的 Protocol 可以避免缺陷跟踪
# 接口面为 Slack 长出一个空操作的 ``create_external_issue``。未来的
# 通知器集成（PagerDuty、Microsoft Teams、通用 webhook）可实现
# :class:`NotifierAdapter`，而无需触碰上面的缺陷跟踪
# Protocol。


class DefectEvent(BaseModel):
    """与适配器无关的载荷，表示一个值得通知的缺陷。

    对应 :class:`divine_db.models.defect.Defect` 中下游通知会展示的那部分列（标题、严重级别、公开 id、执行回链、诊断类别）。通知器适配器负责把它渲染成自己的线格式（Slack Block Kit、PagerDuty 事件等）——它不得为了补齐字段回查数据库。
    """

    model_config = ConfigDict(extra="forbid")

    defect_id: str = Field(description="Divine 内部缺陷 ID（cuid）。")
    defect_public_id: str = Field(
        description="工作区作用域的公开 ID（如 'DEF-42'），用于人类可读的链接。"
    )
    title: str = Field(min_length=1, max_length=255)
    severity: Severity
    diagnosis_kind: DiagnosisKind
    workspace_id: str
    run_id: str | None = Field(
        default=None, description="指向失败执行的反向引用（可能为空）。"
    )
    test_case_public_id: str | None = Field(
        default=None,
        description="失败测试用例的公开 ID（用于通知中的反向链接）。",
    )
    divine_base_url: str | None = Field(
        default=None,
        description="适配器拼接深链时使用的 Divine 基础 URL（可在浏览器中打开）。",
    )


class NotificationResult(BaseModel):
    """:meth:`NotifierAdapter.send_notification` 的返回结构。

    成功时 ``sent=True``；可选的 ``message_id`` 暴露远端系统返回的任意句柄，便于调用方记日志追溯（Slack 的 incoming webhook 不返回消息 id，因此对 Slack 恒为 ``None``）。失败时 ``sent=False``，``error`` 承载可读消息，供 ARQ 任务据此决定是否重试。
    """

    model_config = ConfigDict(extra="forbid")

    sent: bool
    message_id: str | None = None
    error: str | None = None


@runtime_checkable
class NotifierAdapter(Protocol):
    """每个通知器适配器（Slack / PagerDuty / Teams / …）都要实现的契约。

    标记为 ``@runtime_checkable``，使调用点能对注册表做 ``isinstance(adapter, NotifierAdapter)``，而无需各适配器显式继承 Protocol。通知器适配器刻意与 :class:`IssueTrackerAdapter` 分离，因为 Slack 式 webhook 既没有缺陷 id 语义，也没有状态流转语义。
    """

    kind: IntegrationKind

    async def test_connection(self) -> ConnectionTestResult:
        """往返调用远端系统，确认 webhook / API 令牌有效。

        对 Slack 而言这会发一条「Divine connection test」消息（Q9——有侵扰性，但调用前已通过 UI 对话框确认）。失败时返回 ``ConnectionTestResult(ok=False, error=<message>)`` 而不抛异常，便于前端就地渲染错误。
        """
        ...

    async def send_notification(
        self,
        event: DefectEvent,
        config: dict[str, Any],
        secrets: dict[str, Any],
    ) -> NotificationResult:
        """为 ``event`` 发送一条通知，并返回是否送达。

        实现方由 ``event`` 构造线载荷，从 ``secrets`` 中取所需的密文材料（适配器由调用方拿到已解密的字典；磁盘上的 blob 经 ``EncryptedBytes`` 做 AES-GCM 加密），然后 POST / publish。

        终态失败时抛 :class:`AdapterError`（或其子类），使 ARQ 任务的重试策略可以决定退避重试还是把集成标为 ``status=error``。
        """
        ...
