"""具体的 :class:`JiraAdapter`——对内置 ``jirac-mcp`` 的薄封装。

本适配器刻意只是内置 ``jirac-mcp`` Rust 二进制（版本钉在 ``jira-mcp-v2.0.1``，由 M1d-1 注册进 ``mcp_providers``）之上的**薄壳**。每次工具调用都委派给构造时收到的 :class:`JiraMcpClient` Protocol——没有 Python ``httpx`` 的 Jira REST 客户端，也没有 OAuth 3LO（``jirac-mcp`` 二进制不支持）。

每次调用注入的环境契约（使该二进制从不读 ``~/.config/jira/config.toml``）：

* ``JIRA_URL``       —— 工作区的 Jira 基地址。
* ``JIRA_EMAIL``     —— 账号邮箱（Cloud）或用户名（Data Center basic）。
* ``JIRA_TOKEN``     —— API 令牌（Cloud）/ PAT（Data Center）。
* ``JIRA_AUTH_TYPE`` —— 取 ``cloud_api_token`` / ``datacenter_pat`` / ``datacenter_basic`` 之一。
* ``JIRA_DEPLOYMENT`` —— ``cloud`` 或 ``data_center``。

密钥在构造时**一次性**解密（Integration 记录的 ``secrets_encrypted`` 列存放含上述四/五个值的 JSON blob；``EncryptedBytes`` 读取时本就返回明文，但我们仍走 :class:`JiraCrypto` Protocol，使生产接线可传真实的 ``packages/core/crypto`` 实例，而测试可传恒等桩）。

状态与严重级别映射（Python 侧默认值，可按集成经 ``Integration.config['status_map']`` 覆盖）：

* :class:`DefectStatus.OPEN`         → ``"To Do"``
* :class:`DefectStatus.IN_PROGRESS`  → ``"In Progress"``
* :class:`DefectStatus.RESOLVED`     → ``"Resolved"``
* :class:`DefectStatus.CLOSED`       → ``"Done"``
* :class:`DefectStatus.WONT_FIX`     → ``"Won't Do"``

* :class:`Severity.LOW`      → ``"P4"``
* :class:`Severity.MEDIUM`   → ``"P3"``
* :class:`Severity.HIGH`     → ``"P2"``
* :class:`Severity.CRITICAL` → ``"P1"``

错误翻译：底层 MCP 层抛出的每个 :class:`divine_mcp.errors.McpError` 都会翻译成 :mod:`divine_api.integrations.base` 里的某个 ``Adapter*`` 异常类型，使下游的 :class:`AdapterError` 捕获不必特判 MCP 的错误层次。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Protocol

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

# ---------------------------------------------------------------------------
# 外部协作者 Protocol（刻意做得很小，使 apps/api 运行时不依赖
# ``divine_mcp`` 包；M1d-19 在 lifespan 时接线真实实现）。
# 在 lifespan 阶段）。
# ---------------------------------------------------------------------------


class JiraMcpClient(Protocol):
    """:class:`JiraAdapter` 需要 MCP 层提供的最小接口面。

    生产接线（M1d-19）基于 :class:`divine_mcp.invoker.McpInvoker` 加一个按调用的 ``env_overrides`` 开关实现它。测试注入与该签名一致的 ``AsyncMock``。

    :meth:`invoke` 的返回结构是工具调用 stdout 解析出的 JSON——Jira 的 MCP 工具总在 stdout 返回一个 JSON 文档。任何传输 / 工具失败都抛 :class:`divine_mcp.errors.McpError`（或其子类）；适配器捕获后重抛为某个 :class:`AdapterError` 子类。
    """

    async def invoke(
        self,
        *,
        provider: str,
        tool: str,
        arguments: dict[str, object],
        env_overrides: dict[str, str],
    ) -> dict[str, object]: ...


class JiraCrypto(Protocol):
    """Integration 记录密钥 blob 的解密协议。

    生产接线传 ``packages/core/crypto.decrypt``（或它的薄封装）。测试传恒等可调用对象，因为 ``EncryptedBytes`` SQLAlchemy 列读取时已返回明文——保留该 Protocol 是为了与任务规格对称（``decrypts integration.secrets_json_encrypted once``），并留下唯一的接缝，便于日后换上真正由 KMS 支撑的加密。
    """

    def decrypt(self, blob: str) -> str: ...


# ---------------------------------------------------------------------------
# 映射默认值
# ---------------------------------------------------------------------------

# 规范的正向映射：:class:`DefectStatus` → Jira 工作流状态名。
# 工作区在 ``Integration.config['status_map']`` 中的覆盖会叠加在它之上。
_DEFAULT_STATUS_FORWARD: dict[DefectStatus, str] = {
    DefectStatus.OPEN: "To Do",
    DefectStatus.IN_PROGRESS: "In Progress",
    DefectStatus.RESOLVED: "Resolved",
    DefectStatus.CLOSED: "Done",
    DefectStatus.WONT_FIX: "Won't Do",
}

# 外部→DefectStatus 一侧的别名，不覆盖规范的
# 正向映射。例如 Jira 工作流常同时暴露 ``Open`` 与
# ``To Do`` 表示「刚创建」——两者都应映射到 OPEN，但状态流转
# 以规范的 "To Do" 为目标。
_DEFAULT_STATUS_ALIASES: dict[str, DefectStatus] = {
    "Open": DefectStatus.OPEN,
    "Done": DefectStatus.RESOLVED,
    "Wontfix": DefectStatus.WONT_FIX,
    "Won't Fix": DefectStatus.WONT_FIX,
    "Closed": DefectStatus.CLOSED,
}

# :class:`Severity` → Jira 优先级名。Plan-05b §M1d-12 确定了该映射。
_SEVERITY_TO_PRIORITY: dict[Severity, str] = {
    Severity.LOW: "P4",
    Severity.MEDIUM: "P3",
    Severity.HIGH: "P2",
    Severity.CRITICAL: "P1",
}

# 适配器派发时使用的服务商名。由 M1d-1 内置（以该名字
# 注册进 ``mcp_providers`` 表）。
_JIRA_PROVIDER_NAME = "jirac-mcp"

# Integration 配置未指定时使用的默认缺陷类型。
_DEFAULT_ISSUE_TYPE = "Bug"


# ---------------------------------------------------------------------------
# 适配器
# ---------------------------------------------------------------------------


class JiraAdapter:
    """通过 ``jirac-mcp`` 操作 Jira Cloud / Data Center 的缺陷跟踪适配器。

    构造期副作用（一次性）：
      * 把 ``integration.secrets_encrypted`` 解密成 ``dict``（含 ``url`` / ``email`` / ``token`` / ``auth_type`` / ``deployment`` 的 JSON blob）。
      * 一次性构建按调用的环境覆盖字典。
      * 把 ``Integration.config['status_map']`` 的覆盖叠加到 Python 侧默认状态映射上。

    实例是**按 Integration** 而非按进程的：每个需要对话某个 Jira 工作区的请求，都会在 lifespan 时注册于 :data:`adapter_factory_registry` 的工厂里新建一个。
    """

    kind: IntegrationKind = IntegrationKind.JIRA

    def __init__(
        self,
        integration: Integration,
        mcp_client: JiraMcpClient,
        crypto: JiraCrypto,
    ) -> None:
        self._integration = integration
        self._mcp = mcp_client
        # 初始化时解密一次。``EncryptedBytes`` 读取本就返回
        # 明文 JSON blob；``crypto.decrypt`` 是测试用来断言
        # 确实发生解密的接缝（生产中传恒等可调用对象，
        # 因为 SQLAlchemy 类型已经透明解密过）。
        raw = integration.secrets_encrypted
        if raw is None:
            raise AdapterAuthError(f"jira integration {integration.id} has no secrets configured")
        plaintext = crypto.decrypt(raw)
        try:
            secrets = json.loads(plaintext)
        except json.JSONDecodeError as exc:
            raise AdapterAuthError(
                f"jira integration {integration.id} secrets blob is not valid JSON"
            ) from exc
        if not isinstance(secrets, dict):
            raise AdapterAuthError(
                f"jira integration {integration.id} secrets blob is not a JSON object"
            )
        self._secrets: dict[str, str] = {k: str(v) for k, v in secrets.items()}
        self._env_overrides: dict[str, str] = self._build_env_overrides(self._secrets)
        # 状态映射上的工作区覆盖（按 docs/DATA_MODEL.md §3.8）。
        cfg_map = integration.config.get("status_map") if integration.config else None
        self._status_map = self._build_status_map(cfg_map)
        # 默认缺陷类型 / project_key 取自 integration.config——
        # 前端集成页（M1d-25）在连接时写入它们。
        self._project_key: str | None = (
            integration.config.get("project_key") if integration.config else None
        )
        self._issue_type: str = (
            integration.config.get("issue_type") if integration.config else None
        ) or _DEFAULT_ISSUE_TYPE

    # ------------------------------------------------------------------
    # 构造辅助
    # ------------------------------------------------------------------

    @staticmethod
    def _build_env_overrides(secrets: dict[str, str]) -> dict[str, str]:
        """把解密后的密钥字典翻译成 ``JIRA_*`` 环境契约。

        缺少必填字段时在构造期抛 :class:`AdapterAuthError`，使前端集成页能就地提示「字段缺失」，而不是等 ARQ 任务稍后炸掉。
        """
        try:
            url = secrets["url"]
            email = secrets["email"]
            token = secrets["token"]
        except KeyError as exc:
            raise AdapterAuthError(
                f"jira secrets blob missing required field: {exc.args[0]}"
            ) from exc
        auth_type = secrets.get("auth_type", "cloud_api_token")
        deployment = secrets.get("deployment", "cloud")
        if auth_type not in {"cloud_api_token", "datacenter_pat", "datacenter_basic"}:
            raise AdapterAuthError(
                f"jira auth_type must be cloud_api_token | datacenter_pat | datacenter_basic, "
                f"got {auth_type!r}"
            )
        if deployment not in {"cloud", "data_center"}:
            raise AdapterAuthError(
                f"jira deployment must be cloud | data_center, got {deployment!r}"
            )
        return {
            "JIRA_URL": url,
            "JIRA_EMAIL": email,
            "JIRA_TOKEN": token,
            "JIRA_AUTH_TYPE": auth_type,
            "JIRA_DEPLOYMENT": deployment,
        }

    @staticmethod
    def _build_status_map(overrides: object) -> StatusMap:
        """把工作区的 status_map 覆盖叠加到规范默认值之上。"""
        forward: dict[DefectStatus, str] = dict(_DEFAULT_STATUS_FORWARD)
        if isinstance(overrides, dict):
            for k, v in overrides.items():
                try:
                    ds = DefectStatus(k)
                except ValueError:
                    # 用户覆盖里出现未知的 DefectStatus 名称 → 忽略，
                    # 而不是 500；前端会展示规范名称。
                    continue
                if isinstance(v, str) and v:
                    forward[ds] = v
        sm = StatusMap(forward)
        # 无条件注册别名——它们只拓宽反向映射，
        # 不覆盖规范的正向目标。
        for ext_name, ds in _DEFAULT_STATUS_ALIASES.items():
            sm.register_alias(ext_name, ds)
        return sm

    # ------------------------------------------------------------------
    # MCP 管道
    # ------------------------------------------------------------------

    async def _invoke(self, tool: str, arguments: dict[str, object]) -> dict[str, object]:
        """带着我们的环境覆盖，把一次工具调用委派给 MCP 层。

        把 :class:`divine_mcp.errors.McpError` 子类翻译成适配器自己的 :class:`AdapterError` 层次，使调用点只需捕获一个基类。翻译矩阵：

        * :class:`McpToolTimeout` → :class:`AdapterTimeoutError`
        * 消息形似 401/403 的 :class:`McpError` → :class:`AdapterAuthError`
        * 消息形似 429 的 :class:`McpError` → :class:`AdapterRateLimitError`
        * 其余 → :class:`AdapterRemoteError`
        """
        # 局部导入：让 ``divine_mcp`` 不进入 ``apps/api`` 的导入图，
        # 以照顾不带 MCP 运行时的环境（例如把 runner 编译掉的
        # 精简构建）。生产接线会在 lifespan 时
        # 构造生产客户端那一刻导入一次。
        from divine_mcp.errors import McpError, McpToolTimeout

        try:
            return await self._mcp.invoke(
                provider=_JIRA_PROVIDER_NAME,
                tool=tool,
                arguments=arguments,
                env_overrides=self._env_overrides,
            )
        except McpToolTimeout as exc:
            raise AdapterTimeoutError(f"jira tool {tool} timed out: {exc}") from exc
        except McpError as exc:
            msg = str(exc)
            lowered = msg.lower()
            if any(tok in lowered for tok in ("401", "403", "unauthorized", "forbidden")):
                raise AdapterAuthError(f"jira {tool}: {msg}") from exc
            if "429" in msg or "rate limit" in lowered:
                raise AdapterRateLimitError(f"jira {tool}: {msg}") from exc
            raise AdapterRemoteError(f"jira {tool}: {msg}") from exc

    # ------------------------------------------------------------------
    # IssueTrackerAdapter Protocol 接口面
    # ------------------------------------------------------------------

    async def test_connection(self) -> ConnectionTestResult:
        """经 ``jira_api_request`` 往返 ``/rest/api/3/myself``。

        任何认证失败都返回 ``ok=False`` 并带 ``"JIRA_AUTH"`` 哨兵值而不抛异常——前端就地渲染错误，M1d-19 接口不会 500。
        """
        try:
            payload = await self._invoke(
                "jira_api_request",
                {"method": "GET", "path": "/rest/api/3/myself"},
            )
        except AdapterAuthError as exc:
            return ConnectionTestResult(ok=False, error=f"JIRA_AUTH: {exc}")
        except AdapterRateLimitError as exc:
            return ConnectionTestResult(ok=False, error=f"JIRA_RATE_LIMIT: {exc}")
        except AdapterTimeoutError as exc:
            return ConnectionTestResult(ok=False, error=f"JIRA_TIMEOUT: {exc}")
        except AdapterRemoteError as exc:
            return ConnectionTestResult(ok=False, error=f"JIRA_REMOTE: {exc}")
        body = _unwrap_result(payload)
        return ConnectionTestResult(
            ok=True,
            account_id=_str_or_none(body.get("accountId")),
            display_name=_str_or_none(body.get("displayName")),
        )

    async def create_external_issue(self, body: ExternalIssueInput) -> ExternalIssue:
        """经 ``jira_issue_create`` 创建 Jira 缺陷。"""
        if not self._project_key:
            raise AdapterRemoteError(
                "jira integration is missing config.project_key — "
                "cannot create issues without a target project"
            )
        args: dict[str, object] = {
            "project_key": self._project_key,
            "issue_type": self._issue_type,
            "summary": body.title,
            "description": body.description or "",
            "priority": _SEVERITY_TO_PRIORITY.get(body.severity, "P3"),
            "labels": list(body.labels),
        }
        if body.assignee_external_id:
            args["assignee"] = body.assignee_external_id
        result = await self._invoke("jira_issue_create", args)
        return self._to_external_issue(result)

    async def update_external_issue(
        self, external_key: str, body: ExternalIssueInput
    ) -> ExternalIssue:
        """经 ``jira_issue_update`` 修补缺陷，再用 ``jira_issue_view`` 刷新。"""
        args: dict[str, object] = {
            "key": external_key,
            "summary": body.title,
            "description": body.description or "",
            "priority": _SEVERITY_TO_PRIORITY.get(body.severity, "P3"),
            "labels": list(body.labels),
        }
        if body.assignee_external_id:
            args["assignee"] = body.assignee_external_id
        result = await self._invoke("jira_issue_update", args)
        # ``jira_issue_update`` 未必回显完整缺陷载荷——因此再
        # 走一趟 ``jira_issue_view``，让调用方拿到带当前
        # external_status 的崭新 ExternalIssue。
        refreshed = await self._invoke("jira_issue_view", {"key": external_key})
        merged = {**_unwrap_result(result), **_unwrap_result(refreshed)}
        return self._to_external_issue({"result": merged})

    async def fetch_external_issue(self, external_key: str) -> ExternalIssue:
        """只读调用 ``jira_issue_view`` 以刷新实时的 :class:`ExternalIssue`。"""
        result = await self._invoke("jira_issue_view", {"key": external_key})
        return self._to_external_issue(result)

    async def transition_status(self, external_key: str, new_status: DefectStatus) -> None:
        """先解析工作流 transition id，再调用 ``jira_issue_transition``。"""
        target_name = self._status_map.defect_to_external(new_status)
        if target_name is None:
            raise AdapterRemoteError(
                f"jira status map has no entry for DefectStatus.{new_status.value}"
            )
        listing = await self._invoke("jira_issue_transitions_list", {"key": external_key})
        transition_id = _pick_transition_id(listing, target_name)
        if transition_id is None:
            raise AdapterRemoteError(
                f"jira issue {external_key} has no transition to {target_name!r}"
            )
        await self._invoke(
            "jira_issue_transition",
            {"key": external_key, "transition": transition_id},
        )

    def map_external_status_to_defect_status(self, external_status: str) -> DefectStatus | None:
        """把 Jira 状态名翻译成 :class:`DefectStatus`（不区分大小写）。"""
        return self._status_map.external_to_defect(external_status)

    # ------------------------------------------------------------------
    # 内部辅助
    # 内部辅助函数

    def _to_external_issue(self, payload: dict[str, object]) -> ExternalIssue:
        """由 ``jirac-mcp`` 响应构建 :class:`ExternalIssue`。

        ``jirac-mcp`` 会把每个响应包成 ``{"result": {...}}``。包装与未包装两种形态都接受，使该辅助函数对 ``create``（已包装）与 ``view``（同样已包装）保持一致可用。
        """
        body = _unwrap_result(payload)
        external_key = _str_or_none(body.get("key")) or ""
        external_id = _str_or_none(body.get("id")) or external_key
        url = _str_or_none(body.get("url")) or _build_browse_url(
            self._env_overrides["JIRA_URL"], external_key
        )
        # 状态可能以嵌套的 ``{"name": "..."}`` 对象出现在
        # ``fields.status`` 路径上（Jira REST 形态），也可能是扁平字符串（某些
        # MCP 工具实现会把它拍平）。
        external_status = _extract_status(body)
        if not external_key:
            raise AdapterRemoteError(f"jira response missing 'key' field — got {sorted(body)!r}")
        return ExternalIssue(
            external_id=external_id,
            external_key=external_key,
            external_url=url,
            external_status=external_status,
            raw_payload=body,
        )


# ---------------------------------------------------------------------------
# 模块级辅助函数（保持为自由函数，便于单元测试
# 无需实例化适配器就能直接调用）。
# ---------------------------------------------------------------------------


def _unwrap_result(payload: dict[str, object]) -> dict[str, object]:
    """若 ``payload['result']`` 像包装信封则返回它，否则返回 payload 本身。"""
    inner = payload.get("result")
    if isinstance(inner, dict):
        return inner
    return payload


def _str_or_none(value: object) -> str | None:
    """把任意 JSON 标量收窄为 ``str | None``。"""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value)


def _build_browse_url(base_url: str, key: str) -> str:
    """当 API 未给出时，构造人类可打开的 ``/browse/<KEY>`` URL。"""
    trimmed = base_url.rstrip("/")
    return f"{trimmed}/browse/{key}" if key else trimmed


def _extract_status(body: dict[str, object]) -> str:
    """从 Jira 缺陷载荷中取出工作流状态名。

    扁平（``{"status": "In Progress"}``）与嵌套（``{"fields": {"status": {"name": "In Progress"}}}``）两种形态都能容忍——生产环境里各版本 jirac-mcp 的工具实现拍平方式并不一致。
    """
    flat = body.get("status")
    if isinstance(flat, str):
        return flat
    if isinstance(flat, dict):
        name = flat.get("name")
        if isinstance(name, str):
            return name
    fields = body.get("fields")
    if isinstance(fields, dict):
        status = fields.get("status")
        if isinstance(status, dict):
            name = status.get("name")
            if isinstance(name, str):
                return name
        if isinstance(status, str):
            return status
    return ""


def _pick_transition_id(payload: dict[str, object], target_name: str) -> str | None:
    """找出目标状态匹配 ``target_name`` 的工作流 transition id。

    ``jira_issue_transitions_list`` 返回一组 transition；每个都带 ``id`` 与 ``to.name``（Jira REST 形态）。名称匹配不区分大小写，以容忍工作流改名漂移。
    """
    body = _unwrap_result(payload)
    transitions = body.get("transitions")
    if not isinstance(transitions, list):
        # 有些 MCP 服务器会拍平成顶层列表。
        transitions = body.get("result") if isinstance(body.get("result"), list) else None
    if not isinstance(transitions, list):
        return None
    target_norm = target_name.casefold()
    for t in transitions:
        if not isinstance(t, dict):
            continue
        to = t.get("to")
        to_name = ""
        if isinstance(to, dict):
            to_name = str(to.get("name", ""))
        elif isinstance(to, str):
            to_name = to
        # 再回落到 transition 自身的 ``name`` 字段——有些 MCP
        # 工具把 ``to.name`` 拍平到了 transition 上。
        if not to_name:
            to_name = str(t.get("name", ""))
        if to_name.casefold() == target_norm:
            tid = t.get("id")
            if isinstance(tid, (str, int)):
                return str(tid)
    return None


# ---------------------------------------------------------------------------
# 工厂注册表——进程级映射，从 IntegrationKind 指向一个可调用对象，
# 它由 (Integration, JiraMcpClient, JiraCrypto) 三元组构建具体适配器。
# 由 lifespan 接线；由 ``IntegrationService.sync_external``（M1d-19）
# 与自动归档器（M1d-10）消费。
# ---------------------------------------------------------------------------


class _IdentityCrypto:
    """当 ``EncryptedBytes`` 已返回明文时使用的空操作加密。

    生产接线日后可换成由 KMS 支撑的实现；该空操作保留接缝，又不强迫每个调用方依赖 :mod:`divine_core.crypto`。
    """

    @staticmethod
    def decrypt(blob: str) -> str:
        return blob
