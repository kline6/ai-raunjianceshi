"""Linear 缺陷跟踪适配器——用 `httpx` 直连 Linear GraphQL API（M1d-13）。

Linear 没有可自托管的 MCP 服务器（官方版本仅在托管环境提供，会破坏我们 ZERO/air-gap 的承诺），因此本适配器直接访问 ``https://api.linear.app/graphql``，使用由 FastAPI lifespan 注入的共享 :class:`httpx.AsyncClient`。它保持为一个薄的 GraphQL 客户端——若 Linear 日后发布自托管构建，M2 时可重新实现为 MCP 封装。

**认证。** v1.0 仅支持个人访问令牌（PAT）。Linear 文档要求把原始 PAT 放在 ``Authorization`` 头里，**不带** ``Bearer`` 前缀；适配器有意不添加 ``Bearer ``。OAuth 随 M5 落地。

**线路形态。** 五个 Protocol 方法都汇总到一个 ``_gql`` 辅助函数：POST ``{"query", "variables"}`` JSON，并拆解 ``data`` / ``errors``。HTTP 错误翻译进 :class:`AdapterError` 层次，使 ``DefectAutoFiler`` / ``IntegrationService.sync_external`` 只需 ``except AdapterError``。

**映射。**

* :class:`Severity` → Linear 优先级枚举：``LOW=4, MEDIUM=3, HIGH=2, CRITICAL=1``（Linear：1=Urgent .. 4=Low，0=No priority）。
* :class:`DefectStatus` → Linear 工作流状态**名称**（按团队经 ``workflowStates`` 查询解析，再 ``issueUpdate(input: { stateId })``）。默认映射：``OPEN→Backlog, IN_PROGRESS→In Progress, RESOLVED→Done, CLOSED→Done, WONT_FIX→Canceled``。可经 ``integration.config['status_map']`` 覆盖。

**不在范围内（推迟到 M5/M2）。** Linear OAuth、webhook 反向同步、项目 / 周期分配、MCP 封装。
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Protocol

import httpx
from divine_shared.domain.enums import DefectStatus, IntegrationKind, Severity

from divine_api.integrations.base import (
    AdapterAuthError,
    AdapterRateLimitError,
    AdapterRemoteError,
    AdapterTimeoutError,
    ConnectionTestResult,
    ExternalIssue,
    ExternalIssueInput,
    StatusMap,
)

if TYPE_CHECKING:
    from divine_db.models.integration import Integration

logger = logging.getLogger(__name__)

LINEAR_GRAPHQL_URL = "https://api.linear.app/graphql"
LINEAR_HTTP_TIMEOUT_SECONDS = 10.0

# 默认的 :class:`DefectStatus` → Linear 工作流状态**名称**映射。
# CLOSED 并入 "Done"，因为 Linear 的 "completed" 终态
# 没有单独的 "Closed"——Divine 为自身的审计轨迹区分 RESOLVED 与 CLOSED，
# 而 Linear 用户看到的两者都是 Done。
DEFAULT_STATUS_MAP: dict[DefectStatus, str] = {
    DefectStatus.OPEN: "Backlog",
    DefectStatus.IN_PROGRESS: "In Progress",
    DefectStatus.RESOLVED: "Done",
    DefectStatus.CLOSED: "Done",
    DefectStatus.WONT_FIX: "Canceled",
}

# 初始化时学到的反向别名，使 webhook 载荷 / 入站状态
# 名称也能干净地映射回来。"Triage" 是 Linear 位于 Backlog 之前的状态，
# 并入 OPEN；"Todo" 是 backlog 工作中显式的非默认名称。
_DEFAULT_REVERSE_ALIASES: dict[str, DefectStatus] = {
    "Triage": DefectStatus.OPEN,
    "Todo": DefectStatus.OPEN,
    "In Review": DefectStatus.IN_PROGRESS,
    "Duplicate": DefectStatus.WONT_FIX,
}

# :class:`Severity` → Linear 优先级枚举（Linear：0=No priority，1=Urgent，
# 2=High，3=Medium，4=Low）。
SEVERITY_TO_PRIORITY: dict[Severity, int] = {
    Severity.CRITICAL: 1,
    Severity.HIGH: 2,
    Severity.MEDIUM: 3,
    Severity.LOW: 4,
}


class CryptoService(Protocol):
    """适配器解密集成密钥 blob 所需的最小 Protocol。

    生产接线使用 :class:`divine_core.crypto.EncryptedBytes`，它在 SQLAlchemy 加载时就把该列自动解密为 JSON 编码的明文字符串——因此 :class:`DefaultCryptoService` 中的默认实现只是对列返回的内容做 ``json.loads``。测试可换成从内存映射取值的 mock，无需触碰 AES 密钥夹具。
    """

    def decrypt(self, blob: str) -> dict[str, str]:
        """把 ``blob`` 解密成 ``{ "LINEAR_API_KEY": ... }`` 形态的字典。"""
        ...


class DefaultCryptoService:
    """基于自动解密列的默认 :class:`CryptoService` 实现。

    ``Integration.secrets_encrypted`` 经 ``EncryptedBytes`` SQLAlchemy 列类型暴露为 ``str | None``——AES-GCM 解密已在 ``process_result_value`` 中完成。明文是编码 ``{ "LINEAR_API_KEY": "lin_api_..." }`` 的 JSON 字符串；本实现负责解析它。
    """

    def decrypt(self, blob: str) -> dict[str, str]:
        """对已解密的密钥载荷做 JSON 解码。"""
        parsed = json.loads(blob)
        if not isinstance(parsed, dict):
            raise ValueError("Linear secrets payload must be a JSON object")
        # 把值类型强制为 str，使调用方拿到带类型的字典（mypy strict）。
        return {str(k): str(v) for k, v in parsed.items()}


def _build_status_map(override: dict[str, str] | None) -> StatusMap:
    """把 :data:`DEFAULT_STATUS_MAP` 与按集成的覆盖合并。

    覆盖的键是 :class:`DefectStatus` 的 ``str`` 值（``"OPEN"`` 等），值是 Linear 的外部状态名。未知的键记一条警告并跳过，使 ``integration.config`` 里的笔误不会把适配器打成 500。
    """
    merged: dict[DefectStatus, str] = dict(DEFAULT_STATUS_MAP)
    if override:
        for raw_key, raw_value in override.items():
            try:
                key = DefectStatus(raw_key)
            except ValueError:
                logger.warning(
                    "linear_adapter.status_map.unknown_key",
                    extra={"key": raw_key},
                )
                continue
            merged[key] = str(raw_value)
    sm = StatusMap(merged)
    for ext_name, ds in _DEFAULT_REVERSE_ALIASES.items():
        sm.register_alias(ext_name, ds)
    return sm


class LinearAdapter:
    """由 Linear GraphQL API 支撑的 :class:`IssueTrackerAdapter` 实现。

    构造器注入：

    * ``integration``——携带 ``config``（必须含 ``team_id``；可选 ``status_map``）与 ``secrets_encrypted``（JSON ``{ "LINEAR_API_KEY": "lin_api_..." }``）的 :class:`Integration` 记录。
    * ``http_client``——来自 FastAPI lifespan 的共享 :class:`httpx.AsyncClient`，使 TLS 连接池在请求 / 适配器之间复用。
    * ``crypto``——:class:`CryptoService` Protocol；默认为 :class:`DefaultCryptoService`，它只对自动解密的列 blob 做 JSON 解码。

    在线路上无状态：没有令牌缓存，也没有项目查询的记忆化。但工作流状态列表**会**在适配器实例生命周期内缓存，因为它极少变化，否则每次 ``transition_status`` 解析状态 id 都要多一次往返。
    """

    kind: IntegrationKind = IntegrationKind.LINEAR

    def __init__(
        self,
        *,
        integration: Integration,
        http_client: httpx.AsyncClient,
        crypto: CryptoService | None = None,
    ) -> None:
        self._integration = integration
        self._http = http_client
        self._crypto: CryptoService = crypto if crypto is not None else DefaultCryptoService()
        self._team_id = self._read_team_id()
        self._status_map = _build_status_map(self._read_status_map_override())
        # 缓存的工作流状态名 → id 映射（懒加载，按适配器）。由
        # ``_resolve_state_id`` 在首次 ``transition_status`` 调用时填充。
        # 留在进程内，让缓存预热后的 ``transition_status``
        # 只需一次变更调用。
        self._workflow_states_cache: dict[str, str] | None = None

    # ------------------------------------------------------------------
    # 配置辅助
    # ------------------------------------------------------------------

    def _read_team_id(self) -> str:
        team_id = self._integration.config.get("team_id") if self._integration.config else None
        if not isinstance(team_id, str) or not team_id:
            raise AdapterRemoteError(
                "Linear integration.config['team_id'] missing — set the Linear team UUID"
            )
        return team_id

    def _read_status_map_override(self) -> dict[str, str] | None:
        if not self._integration.config:
            return None
        raw = self._integration.config.get("status_map")
        if raw is None:
            return None
        if not isinstance(raw, dict):
            logger.warning(
                "linear_adapter.status_map.invalid_shape",
                extra={"got": type(raw).__name__},
            )
            return None
        # 把键/值强制为 str，避免合并步骤被旧数据库记录里
        # 残留的奇异 JSONB 结构噎住。
        return {str(k): str(v) for k, v in raw.items()}

    def _api_key(self) -> str:
        blob = self._integration.secrets_encrypted
        if not blob:
            raise AdapterAuthError("Linear integration has no PAT configured")
        try:
            secrets = self._crypto.decrypt(blob)
        except Exception as exc:  # pragma: no cover——密钥损坏属罕见情况
            raise AdapterAuthError(f"Linear secret decryption failed: {exc}") from exc
        api_key = secrets.get("LINEAR_API_KEY")
        if not api_key:
            raise AdapterAuthError("Linear integration secret missing LINEAR_API_KEY")
        return api_key

    # ------------------------------------------------------------------
    # GraphQL 传输
    # ------------------------------------------------------------------

    async def _gql(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST 一个 GraphQL 操作，拆出 ``data`` / 翻译错误。

        成功响应返回其 ``data`` 块。翻译规则：

        * 401 / 403 → :class:`AdapterAuthError`
        * 429 → :class:`AdapterRateLimitError`
        * :class:`httpx.TimeoutException` → :class:`AdapterTimeoutError`
        * 其他任何非 2xx → :class:`AdapterRemoteError`
        * 200 但带 ``errors`` 字段 → :class:`AdapterRemoteError`
        """
        token = self._api_key()
        payload: dict[str, Any] = {"query": query, "variables": variables or {}}
        try:
            response = await self._http.post(
                LINEAR_GRAPHQL_URL,
                headers={
                    # Linear 惯例：原始 PAT，不加 ``Bearer`` 前缀。
                    "Authorization": token,
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=LINEAR_HTTP_TIMEOUT_SECONDS,
            )
        except httpx.TimeoutException as exc:
            raise AdapterTimeoutError(
                f"Linear API timed out after {LINEAR_HTTP_TIMEOUT_SECONDS}s"
            ) from exc

        if response.status_code in (401, 403):
            raise AdapterAuthError(
                f"Linear API auth failed ({response.status_code}): "
                "PAT is revoked or insufficient scope"
            )
        if response.status_code == 429:
            raise AdapterRateLimitError(
                "Linear API rate limit hit (429) — runner ARQ will retry with backoff"
            )
        if response.status_code >= 400:
            raise AdapterRemoteError(
                f"Linear API returned {response.status_code}: {response.text[:200]}"
            )

        try:
            body: dict[str, Any] = response.json()
        except ValueError as exc:
            raise AdapterRemoteError(
                f"Linear API returned non-JSON body: {response.text[:200]}"
            ) from exc

        if body.get("errors"):
            raise AdapterRemoteError(f"Linear GraphQL errors: {body['errors']}")
        data = body.get("data")
        if not isinstance(data, dict):
            raise AdapterRemoteError("Linear GraphQL response missing 'data'")
        return data

    # ------------------------------------------------------------------
    # IssueTrackerAdapter 协议
    # ------------------------------------------------------------------

    async def test_connection(self) -> ConnectionTestResult:
        """往返 ``viewer { id name email }``，确认认证与可达性。"""
        query = "query { viewer { id name email } }"
        try:
            data = await self._gql(query)
        except AdapterAuthError as exc:
            return ConnectionTestResult(ok=False, error=f"LINEAR_AUTH: {exc}")
        except AdapterTimeoutError as exc:
            return ConnectionTestResult(ok=False, error=f"LINEAR_TIMEOUT: {exc}")
        except AdapterRateLimitError as exc:
            return ConnectionTestResult(ok=False, error=f"LINEAR_RATE_LIMIT: {exc}")
        except AdapterRemoteError as exc:
            return ConnectionTestResult(ok=False, error=f"LINEAR_REMOTE: {exc}")

        viewer = data.get("viewer")
        if not isinstance(viewer, dict):
            return ConnectionTestResult(ok=False, error="LINEAR_REMOTE: viewer missing")
        return ConnectionTestResult(
            ok=True,
            account_id=str(viewer.get("id") or ""),
            display_name=str(viewer.get("name") or viewer.get("email") or "Linear user"),
        )

    async def create_external_issue(self, body: ExternalIssueInput) -> ExternalIssue:
        """执行 ``issueCreate`` 变更；返回规范的 :class:`ExternalIssue`。"""
        mutation = (
            "mutation IssueCreate($input: IssueCreateInput!) {"
            "  issueCreate(input: $input) {"
            "    success"
            "    issue { id identifier url title state { id name } }"
            "  }"
            "}"
        )
        input_obj: dict[str, Any] = {
            "teamId": self._team_id,
            "title": body.title,
            "description": body.description,
            "priority": SEVERITY_TO_PRIORITY[body.severity],
        }
        # Linear 的标签 id 是 UUID 而非名称——因此只在调用方
        # 已于上游解析好标签时才转发。``ExternalIssueInput.labels``
        # 承载的是人写的字符串，所以我们把它们挂到描述末尾，
        # 而不去冒因未解析的 labelId 被 400 的风险。
        if body.assignee_external_id:
            input_obj["assigneeId"] = body.assignee_external_id

        description = body.description
        meta_lines: list[str] = []
        if body.labels:
            meta_lines.append("**Labels:** " + ", ".join(body.labels))
        if body.run_id:
            meta_lines.append(f"**Run:** `{body.run_id}`")
        if body.test_case_public_id:
            meta_lines.append(f"**Test case:** `{body.test_case_public_id}`")
        meta_lines.append(f"**Divine defect id:** `{body.defect_id}`")
        if meta_lines:
            description = (description + "\n\n---\n" + "\n".join(meta_lines)).strip()
        input_obj["description"] = description

        data = await self._gql(mutation, {"input": input_obj})
        result = data.get("issueCreate")
        if not isinstance(result, dict) or not result.get("success"):
            raise AdapterRemoteError(f"Linear issueCreate failed: {result}")
        issue = result.get("issue")
        if not isinstance(issue, dict):
            raise AdapterRemoteError("Linear issueCreate returned no issue")

        return _issue_payload_to_external(issue)

    async def update_external_issue(
        self, external_key: str, body: ExternalIssueInput
    ) -> ExternalIssue:
        """执行 ``issueUpdate(id:, input:)``；返回刷新后的 :class:`ExternalIssue`。

        Linear 的 ``issueUpdate`` 接受与 ``create`` 相同的数字 id（UUID 字符串）；由于 :meth:`create_external_issue` 把 ``issue.id`` 存进 :attr:`ExternalIssue.external_id`，把 identifier 存进 :attr:`ExternalIssue.external_key`，我们把 ``external_key`` 当作该 id。调用方手里是什么就传什么——按 Linear 文档，该变更同时容忍 UUID 与 ``TEAM-123`` 标识。
        """
        mutation = (
            "mutation IssueUpdate($id: String!, $input: IssueUpdateInput!) {"
            "  issueUpdate(id: $id, input: $input) {"
            "    success"
            "    issue { id identifier url title state { id name } }"
            "  }"
            "}"
        )
        input_obj: dict[str, Any] = {
            "title": body.title,
            "description": body.description,
            "priority": SEVERITY_TO_PRIORITY[body.severity],
        }
        if body.assignee_external_id:
            input_obj["assigneeId"] = body.assignee_external_id

        data = await self._gql(mutation, {"id": external_key, "input": input_obj})
        result = data.get("issueUpdate")
        if not isinstance(result, dict) or not result.get("success"):
            raise AdapterRemoteError(f"Linear issueUpdate failed: {result}")
        issue = result.get("issue")
        if not isinstance(issue, dict):
            raise AdapterRemoteError("Linear issueUpdate returned no issue")
        return _issue_payload_to_external(issue)

    async def fetch_external_issue(self, external_key: str) -> ExternalIssue:
        """只读的 Linear ``issue(id:)`` 查询——刷新状态而不改动。

        实现 :class:`IssueTrackerAdapter` 中 M1d-19 的 ``IntegrationService.sync_external`` 刷新远端实时状态时调用的 Protocol 方法。``external_key`` 可以是 Linear UUID 或 ``TEAM-123`` 标识——两者走同一查询解析。
        """
        query = (
            "query IssueFetch($id: String!) {"
            "  issue(id: $id) { id identifier url title state { id name } }"
            "}"
        )
        data = await self._gql(query, {"id": external_key})
        issue = data.get("issue")
        if not isinstance(issue, dict):
            raise AdapterRemoteError(f"Linear issue {external_key} not found")
        return _issue_payload_to_external(issue)

    async def transition_status(self, external_key: str, new_status: DefectStatus) -> None:
        """把缺陷移动到由 ``new_status`` 映射出的工作流状态。

        两步：(1) 懒加载团队的 ``workflowStates``，以便把规范状态名映射为 Linear 状态 id；(2) 执行 ``issueUpdate(id:, input: { stateId })``。状态列表在适配器生命周期内缓存（极少变化；进程重启时刷新）。
        """
        target_name = self._status_map.defect_to_external(new_status)
        if target_name is None:
            raise AdapterRemoteError(
                f"Linear status_map has no mapping for DefectStatus.{new_status.value}"
            )

        state_id = await self._resolve_state_id(target_name)
        mutation = (
            "mutation IssueTransition($id: String!, $stateId: String!) {"
            "  issueUpdate(id: $id, input: { stateId: $stateId }) {"
            "    success"
            "    issue { id state { id name } }"
            "  }"
            "}"
        )
        data = await self._gql(mutation, {"id": external_key, "stateId": state_id})
        result = data.get("issueUpdate")
        if not isinstance(result, dict) or not result.get("success"):
            raise AdapterRemoteError(f"Linear transition_status failed: {result}")

    def map_external_status_to_defect_status(self, external_status: str) -> DefectStatus | None:
        """把 Linear 状态名翻译回 :class:`DefectStatus`（或 None）。"""
        return self._status_map.external_to_defect(external_status)

    # ------------------------------------------------------------------
    # 内部——工作流状态解析
    # ------------------------------------------------------------------

    async def _resolve_state_id(self, state_name: str) -> str:
        """返回 ``name`` 匹配的 Linear ``WorkflowState.id``。

        首次调用时懒加载并缓存团队完整状态列表。查找不区分大小写，因为 Linear 的状态名会随工作区模板给出小写（"In Progress"）或首字母大写（"Backlog"）。
        """
        if self._workflow_states_cache is None:
            query = (
                "query WorkflowStates($teamId: ID!) {"
                "  workflowStates(filter: { team: { id: { eq: $teamId } } }) {"
                "    nodes { id name }"
                "  }"
                "}"
            )
            data = await self._gql(query, {"teamId": self._team_id})
            states = data.get("workflowStates")
            if not isinstance(states, dict) or not isinstance(states.get("nodes"), list):
                raise AdapterRemoteError("Linear workflowStates response malformed")
            cache: dict[str, str] = {}
            for node in states["nodes"]:
                if not isinstance(node, dict):
                    continue
                name = node.get("name")
                node_id = node.get("id")
                if isinstance(name, str) and isinstance(node_id, str):
                    cache[name.casefold()] = node_id
            self._workflow_states_cache = cache

        state_id = self._workflow_states_cache.get(state_name.casefold())
        if state_id is None:
            raise AdapterRemoteError(
                f"Linear team has no workflow state named '{state_name}' — "
                "configure status_map in integration.config"
            )
        return state_id


def _issue_payload_to_external(issue: dict[str, Any]) -> ExternalIssue:
    """由 Linear ``Issue`` GraphQL 载荷构建 :class:`ExternalIssue`。

    Linear 提供 ``id``（UUID）、``identifier``（例如 ``ENG-123``）、``url`` 以及嵌套的 ``state.name``。若 ``identifier`` 缺失，``external_id`` 与 ``external_key`` 都回落到 ``id``（实践中不应发生，但能让 DTO 在 mypy strict 下非空）。
    """
    external_id = str(issue.get("id") or "")
    external_key = str(issue.get("identifier") or external_id)
    external_url = str(issue.get("url") or "")
    state = issue.get("state") if isinstance(issue.get("state"), dict) else {}
    external_status = str(state.get("name") or "") if isinstance(state, dict) else ""
    return ExternalIssue(
        external_id=external_id or external_key,
        external_key=external_key or external_id,
        external_url=external_url or f"https://linear.app/issue/{external_key}",
        external_status=external_status,
        raw_payload=issue,
    )
