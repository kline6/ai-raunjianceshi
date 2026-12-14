"""GitHubAdapter——对内置 ``github-mcp-server@v1.1.2`` 的薄封装（M1d-14）。

实现要点：

* **线路委派。** 每个缺陷跟踪操作都经 :class:`McpClientProtocol` 交给内置的 ``github-mcp-server`` Go 二进制——适配器自身**从不**为缺陷操作直接说 GitHub 的 REST / GraphQL。该 MCP 二进制以 ``--toolsets issues`` 模式启动（环境变量 ``GITHUB_TOOLSETS=issues``），使其公布的工具体保持在我们实际调用的范围内。
* **认证。** Python 侧唯一的网络调用是铸造 GitHub App installation 访问令牌（``POST /app/installations/{id}/access_tokens``）。得到的短寿命令牌（上游 TTL 约 60 分钟）在进程内以 50 分钟 TTL 缓存，并按调用经 ``env_overrides[GITHUB_PERSONAL_ACCESS_TOKEN]`` 注入，因此它绝不落到 :class:`McpProvider` 记录上。
* **JWT 签名。** 我们直接用 :mod:`cryptography.hazmat.primitives.asymmetric.padding` 签 App JWT（RS256），而不是把 ``PyJWT`` 加入依赖图——:mod:`cryptography` 已随 :mod:`divine_core.crypto` 作为传递依赖存在。
* **状态映射。** GitHub Issues 只有 ``open`` / ``closed`` 两种状态。我们把 IN_PROGRESS 规范化为 ``open``（在办的缺陷保持 open，另加状态标签），把 RESOLVED / CLOSED / WONT_FIX 映射为 ``closed``。严重级别用 ``severity:<critical|high|medium|low>`` 标签表达，经 ``issue_write`` 工具的 ``labels`` 参数施加。
* **错误翻译。** 每个捕获点都把 :class:`McpError` / :class:`httpx.HTTPError` 收拢进 :class:`AdapterError` 子类，使调用点（``DefectAutoFiler``、``IntegrationService.sync_external``）保持单一的 ``except AdapterError`` 块。

本适配器早于通用的 ``packages/mcp`` ``McpClient`` 门面——下面定义的 ``McpClientProtocol`` 只声明我们需要的契约（服务商名、工具名、参数、环境覆盖），以便日后的连接池重构能提供具体实现而不必改动本模块。测试注入一个极简的记录型假实现。
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

import httpx
import structlog
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from divine_mcp.errors import McpError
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
    from collections.abc import Callable

    from divine_db.models.integration import Integration

log = structlog.get_logger(__name__)


# 上游 installation 令牌有效期 60 分钟。我们提前 10 分钟刷新，
# 使进行中的工具调用不会在请求中途撞上过期。
_TOKEN_TTL_SECONDS: int = 50 * 60
# GitHub 对 JWT 的短寿命上限是 10 分钟；我们签 9 分钟，并按 GitHub 文档
# 在 ``iat`` 上留 30 秒时钟偏差余量。
_APP_JWT_LIFETIME_SECONDS: int = 9 * 60
_APP_JWT_SKEW_SECONDS: int = 30
_INSTALLATIONS_URL: str = "https://api.github.com/app/installations/{installation_id}/access_tokens"
_GH_API_VERSION_HEADER: str = "application/vnd.github+json"
_GITHUB_TOOLSETS_VALUE: str = "issues"
_PROVIDER_NAME: str = "github-mcp"


# ---------------------------------------------------------------------------
# 加密 / MCP 客户端 Protocol（小而精的 DI 接缝，便于测试注入假实现）。
# ---------------------------------------------------------------------------


@runtime_checkable
class CryptoServiceProtocol(Protocol):
    """最小 AES-GCM 门面——与 :mod:`divine_core.crypto` 中的辅助函数对应。

    测试注入返回确定性明文 blob 的假实现，因此无需在环境中设置 ``DIVINE_ENCRYPTION_KEY``。
    """

    def decrypt(self, blob: bytes, aad: bytes = b"") -> str:  # pragma: no cover——Protocol 定义
        ...


@dataclass(frozen=True)
class McpInvokeResult:
    """:meth:`McpClientProtocol.invoke` 的规范化返回结构。

    ``output`` 是 JSON 解码后的载荷（当 MCP 工具在其 ``text`` 内容块里返回 JSON 时），``raw_stdout`` 保留原始文本以便调试。适配器代码只消费 ``output``。
    """

    output: dict[str, object]
    raw_stdout: str


@runtime_checkable
class McpClientProtocol(Protocol):
    """GitHub 适配器委派调用的高层 MCP 调用器。

    日后的 ``packages/mcp`` 重构会提供具体实现：从注册表解析 ``provider``、带着给定的 ``env_overrides`` 从池中租一个会话、并把工具的文本 JSON 响应解码进 ``McpInvokeResult.output``。Protocol 形状刻意做窄，使适配器不直接依赖注册表 / 池的类型。
    """

    async def invoke(
        self,
        *,
        provider: str,
        tool: str,
        arguments: dict[str, object],
        env_overrides: dict[str, str],
        workspace_id: str,
    ) -> McpInvokeResult:  # pragma: no cover——Protocol 定义
        ...


# ---------------------------------------------------------------------------
# StatusMap 辅助——GitHub Issues 只有 open / closed。
# ---------------------------------------------------------------------------


def _build_status_map() -> StatusMap:
    """默认的 DefectStatus 与 GitHub Issue 状态映射。

    GitHub Issues 没有工作流状态机，因此 RESOLVED / CLOSED / WONT_FIX 都并入 ``closed``。IN_PROGRESS 保持 ``open``——前端在其上叠一个标签，把细微差别传达给人。

    反向（``external_to_defect``）通过 :meth:`StatusMap.register_alias` 显式注册，使 ``"closed"`` 的 webhook 载荷解析为 :attr:`DefectStatus.CLOSED`（最保守的解释）。
    """
    sm = StatusMap(
        {
            DefectStatus.OPEN: "open",
            DefectStatus.IN_PROGRESS: "open",
            DefectStatus.RESOLVED: "closed",
            DefectStatus.CLOSED: "closed",
            DefectStatus.WONT_FIX: "closed",
        }
    )
    # 反向：为每个外部状态挑选信息量最大的 DefectStatus。
    sm.register_alias("open", DefectStatus.OPEN)
    sm.register_alias("closed", DefectStatus.CLOSED)
    return sm


# 适配器在每次创建时附加的稳定、不重叠的标签集合。
_DIVINE_LABEL: str = "divine"
_SEVERITY_LABEL_PREFIX: str = "severity:"


def _severity_label(severity: Severity) -> str:
    """把 Divine 的 :class:`Severity` 映射为其规范的 GitHub 标签名。"""
    return f"{_SEVERITY_LABEL_PREFIX}{severity.value.lower()}"


# ---------------------------------------------------------------------------
# GitHub App 认证用的 JWT 签名（RS256，不依赖 PyJWT）。
# ---------------------------------------------------------------------------


def _b64url(payload: bytes) -> str:
    """按 JWT 要求裁掉 ``=`` 的 URL 安全 Base64 编码。"""
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")


def _sign_app_jwt(*, app_id: int | str, private_key_pem: str, now: int | None = None) -> str:
    """构建并签名 GitHub App JWT（RS256，9 分钟寿命）。

    按 GitHub 文档，我们把 ``iat`` 设在过去 30 秒以吸收时钟偏差，``exp`` 设在 9 分钟后（远低于 10 分钟硬上限）。``iss`` 声明必须是字符串形式的 App ID。
    """
    issued_at = (now if now is not None else int(time.time())) - _APP_JWT_SKEW_SECONDS
    expires_at = issued_at + _APP_JWT_LIFETIME_SECONDS + _APP_JWT_SKEW_SECONDS
    header = {"alg": "RS256", "typ": "JWT"}
    payload = {"iat": issued_at, "exp": expires_at, "iss": str(app_id)}
    signing_input = (
        _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        + "."
        + _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    )
    key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
    if not isinstance(key, RSAPrivateKey):
        raise AdapterAuthError("GitHub App private key must be an RSA PEM (RS256)")
    signature = key.sign(
        signing_input.encode("ascii"),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    return signing_input + "." + _b64url(signature)


# ---------------------------------------------------------------------------
# GitHubAdapter
# ---------------------------------------------------------------------------


class GitHubAdapter:
    """对内置 ``github-mcp-server`` Go 二进制的薄封装。

    构造参数刻意写全，使 FastAPI lifespan 能把同一批长寿命依赖（mcp_client、加密辅助、``AsyncClient``）传给每个具体适配器，而无需 DI 框架。``integration`` 是持久化的 :class:`Integration` 记录（含 ``config_json.app_id / installation_id / owner / repo``，以及把 App 私钥 PEM 存在 ``"private_key_pem"`` 下的 AES-GCM ``secrets_encrypted``）。

    公开接口面与 :class:`IssueTrackerAdapter` 一致（``kind``、``test_connection``、``create_external_issue``、``update_external_issue``、``transition_status``、``map_external_status_to_defect_status``）。
    """

    kind: IntegrationKind = IntegrationKind.GITHUB

    def __init__(
        self,
        *,
        integration: Integration,
        mcp_client: McpClientProtocol,
        crypto: CryptoServiceProtocol,
        http_client: httpx.AsyncClient,
        status_map: StatusMap | None = None,
        now: Callable[[], float] | None = None,
    ) -> None:
        self.integration = integration
        self.mcp_client = mcp_client
        self.crypto = crypto
        self.http = http_client
        # 测试注入 ``now=lambda: 1234567890`` 来冻结时间，而无需
        # monkey-patch 模块级 ``time.time``。默认走真实墙钟，
        # 使生产代码路径与测试契约完全一致。
        self._now: Callable[[], float] = now if now is not None else time.time
        self._status_map: StatusMap = status_map if status_map is not None else _build_status_map()
        # 令牌缓存以 installation_id 为键——同一工作区的多个适配器
        # （单租户 App）共用一条缓存。按设计该字典不设上限：
        # 工作区的 installation 列表在运行时不会增长。
        self._token_cache: dict[str, tuple[str, float]] = {}

    # ---- 配置访问器 -----------------------------------------

    @property
    def _app_id(self) -> int:
        try:
            return int(self.integration.config["app_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AdapterAuthError("Integration.config.app_id missing or not numeric") from exc

    @property
    def _installation_id(self) -> str:
        try:
            return str(self.integration.config["installation_id"])
        except (KeyError, TypeError) as exc:
            raise AdapterAuthError("Integration.config.installation_id missing") from exc

    @property
    def _owner(self) -> str:
        try:
            return str(self.integration.config["owner"])
        except (KeyError, TypeError) as exc:
            raise AdapterAuthError("Integration.config.owner missing") from exc

    @property
    def _repo(self) -> str:
        try:
            return str(self.integration.config["repo"])
        except (KeyError, TypeError) as exc:
            raise AdapterAuthError("Integration.config.repo missing") from exc

    def _decrypt_private_key_pem(self) -> str:
        """从 ``integration.secrets_encrypted`` 解密 App 私钥 PEM。

        存储结构（AES-GCM 明文）：``{"private_key_pem": "<PEM>"}``。
        """
        secrets_encrypted = self.integration.secrets_encrypted
        if secrets_encrypted is None:
            raise AdapterAuthError("Integration.secrets_encrypted missing for GitHub App")
        # ``Integration.secrets_encrypted`` 声明为 ``EncryptedBytes``，
        # 读取时透明解密为 ``str``——但测试与裸
        # 仓库流程也可能传入加密的 bytes blob。两种都接受。
        if isinstance(secrets_encrypted, bytes):
            plaintext = self.crypto.decrypt(secrets_encrypted)
        else:
            plaintext = str(secrets_encrypted)
        try:
            secrets = json.loads(plaintext)
        except json.JSONDecodeError as exc:
            raise AdapterAuthError("Integration.secrets_encrypted is not valid JSON") from exc
        pem = secrets.get("private_key_pem")
        if not isinstance(pem, str) or not pem.strip():
            raise AdapterAuthError("secrets.private_key_pem missing or not a string")
        return pem

    def _wall_time(self) -> float:
        """获取当前近似单调的墙钟（可被测试注入）。"""
        return float(self._now())

    # ---- App installation 令牌铸造 + 缓存 -----------------------------

    async def _installation_token(self) -> str:
        """返回有效的 installation 令牌；缓存过期时铸造新的。

        缓存 TTL 为 50 分钟（``_TOKEN_TTL_SECONDS``）；之后我们签新的 App JWT、换取 installation 令牌，并按 ``installation_id`` 存下 ``(token, expires_at)``。铸造失败会以 :class:`AdapterAuthError`（401 / 非 2xx）或 :class:`AdapterRemoteError`（网络）暴露。
        """
        cache_key = self._installation_id
        now = self._wall_time()
        cached = self._token_cache.get(cache_key)
        if cached is not None:
            token, expires_at = cached
            if now < expires_at:
                return token

        app_jwt = _sign_app_jwt(
            app_id=self._app_id,
            private_key_pem=self._decrypt_private_key_pem(),
            now=int(now),
        )
        url = _INSTALLATIONS_URL.format(installation_id=cache_key)
        try:
            response = await self.http.post(
                url,
                headers={
                    "Authorization": f"Bearer {app_jwt}",
                    "Accept": _GH_API_VERSION_HEADER,
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                timeout=10.0,
            )
        except httpx.TimeoutException as exc:
            raise AdapterTimeoutError(f"GitHub App token mint timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise AdapterRemoteError(f"GitHub App token mint network error: {exc}") from exc

        if response.status_code in (401, 403):
            raise AdapterAuthError(
                f"GitHub App token mint failed: {response.status_code} {response.text}"
            )
        if response.status_code >= 400:
            raise AdapterRemoteError(
                f"GitHub App token mint failed: {response.status_code} {response.text}"
            )
        try:
            payload = response.json()
            token = payload["token"]
        except (ValueError, KeyError) as exc:
            raise AdapterRemoteError("GitHub App token mint returned unexpected body") from exc
        if not isinstance(token, str) or not token:
            raise AdapterRemoteError("GitHub App token mint returned empty token")

        self._token_cache[cache_key] = (token, now + _TOKEN_TTL_SECONDS)
        return token

    # ---- MCP 调用辅助 -----------------------------------------------

    async def _invoke(self, tool: str, arguments: dict[str, object]) -> dict[str, object]:
        """带环境注入地派发一次针对 ``github-mcp`` 的 MCP 工具调用。

        构建按调用的环境（``GITHUB_PERSONAL_ACCESS_TOKEN`` + ``GITHUB_TOOLSETS=issues``），使密钥从不触碰持久化的 ``McpProvider.env`` blob。把 :class:`McpError` 子类翻译成 :class:`AdapterError` 子类，使调用方只有一个异常基类。
        """
        token = await self._installation_token()
        env_overrides: dict[str, str] = {
            "GITHUB_PERSONAL_ACCESS_TOKEN": token,
            "GITHUB_TOOLSETS": _GITHUB_TOOLSETS_VALUE,
        }
        try:
            result = await self.mcp_client.invoke(
                provider=_PROVIDER_NAME,
                tool=tool,
                arguments=arguments,
                env_overrides=env_overrides,
                workspace_id=self.integration.workspace_id,
            )
        except McpError as exc:
            self._translate_mcp_error(exc)
            raise  # pragma: no cover——_translate_mcp_error 总会抛出
        return result.output

    def _translate_mcp_error(self, exc: McpError) -> None:
        """把 :class:`McpError` 重抛为对应的 :class:`AdapterError`。

        该映射刻意是有损的（把握手 / 连接池 / 服务商不可用都并入 AdapterRemoteError），因为上游调用方只按「认证 / 限流 / 其余」三支分支。
        """
        message = str(exc)
        upper = message.upper()
        # 无论 MCP 层在哪里包装过，都要暴露 GitHub 的 401 / 403（认证失效）——
        # 该二进制把它们以 ``McpToolFailed`` 形式暴露，
        # 并在消息里嵌入 HTTP 状态。
        if "401" in upper or "UNAUTHORIZED" in upper or "BAD CREDENTIALS" in upper:
            raise AdapterAuthError(f"github-mcp auth rejected: {message}") from exc
        if "403" in upper and "RATE LIMIT" in upper:
            raise AdapterRateLimitError(f"github-mcp rate limited: {message}") from exc
        if exc.code == "MCP_TOOL_TIMEOUT":
            raise AdapterTimeoutError(f"github-mcp tool timed out: {message}") from exc
        raise AdapterRemoteError(f"github-mcp tool failed: {message}") from exc

    # ---- IssueTrackerAdapter 接口面 -------------------------------------

    async def test_connection(self) -> ConnectionTestResult:
        """往返最便宜的只读调用。

        我们以 ``per_page=1`` 调 ``list_issues``，使开销恒定在一次 GitHub API 调用，与仓库规模无关。任何失败都返回 ``ConnectionTestResult(ok=False, error=...)`` 而不抛异常，使集成页就地渲染错误。
        """
        try:
            await self._invoke(
                "list_issues",
                {
                    "owner": self._owner,
                    "repo": self._repo,
                    "state": "open",
                    "per_page": 1,
                },
            )
        except AdapterAuthError as exc:
            return ConnectionTestResult(ok=False, error=f"Authentication failed: {exc}")
        except (AdapterTimeoutError, AdapterRateLimitError, AdapterRemoteError) as exc:
            return ConnectionTestResult(ok=False, error=str(exc))
        return ConnectionTestResult(
            ok=True,
            account_id=str(self._app_id),
            display_name=f"{self._owner}/{self._repo}",
        )

    async def create_external_issue(self, body: ExternalIssueInput) -> ExternalIssue:
        """经 ``issue_write``（action=create）创建新的 GitHub issue。

        施加的标签：一个稳定的 ``divine`` 来源标签，加上严重级别前缀标签（例如 ``severity:high``）。调用方提供的 ``body.labels`` 以确定性方式并入（去重 + 排序），使同样输入产出同样的线载荷。
        """
        labels = _merge_labels(body.labels, body.severity)
        arguments: dict[str, object] = {
            "action": "create",
            "owner": self._owner,
            "repo": self._repo,
            "title": body.title,
            "body": body.description,
            "labels": labels,
        }
        if body.assignee_external_id:
            arguments["assignees"] = [body.assignee_external_id]
        output = await self._invoke("issue_write", arguments)
        return self._to_external_issue(output)

    async def update_external_issue(
        self, external_key: str, body: ExternalIssueInput
    ) -> ExternalIssue:
        """经 ``issue_write``（action=update）修补已有 issue。

        ``external_key`` 是 GitHub issue 编号（例如 ``"#42"`` 或 ``"42"``）。我们防御性地剥掉前导 ``#``，省得调用方操心。
        """
        issue_number = _parse_issue_number(external_key)
        labels = _merge_labels(body.labels, body.severity)
        arguments: dict[str, object] = {
            "action": "update",
            "owner": self._owner,
            "repo": self._repo,
            "issue_number": issue_number,
            "title": body.title,
            "body": body.description,
            "labels": labels,
        }
        if body.assignee_external_id:
            arguments["assignees"] = [body.assignee_external_id]
        output = await self._invoke("issue_write", arguments)
        return self._to_external_issue(output)

    async def fetch_external_issue(self, external_key: str) -> ExternalIssue:
        """只读调用 ``issue_read`` 以刷新实时的 :class:`ExternalIssue`。"""
        issue_number = _parse_issue_number(external_key)
        output = await self._invoke(
            "issue_read",
            {
                "action": "get",
                "owner": self._owner,
                "repo": self._repo,
                "issue_number": issue_number,
            },
        )
        return self._to_external_issue(output)

    async def transition_status(self, external_key: str, new_status: DefectStatus) -> None:
        """按 :class:`StatusMap` 把 issue 移到 ``open`` / ``closed``。

        我们用 ``issue_write`` 的 ``action=update`` 与解析出的状态，而不是 GitHub 特有的 ``add_issue_comment`` 流程，使未来的 webhook 接收端能把该合成事件确定性地映射回 Divine 的 DefectStatus。
        """
        target = self._status_map.defect_to_external(new_status)
        if target is None:
            raise AdapterRemoteError(
                f"DefectStatus {new_status.value} has no GitHub mapping in status_map"
            )
        issue_number = _parse_issue_number(external_key)
        await self._invoke(
            "issue_write",
            {
                "action": "update",
                "owner": self._owner,
                "repo": self._repo,
                "issue_number": issue_number,
                "state": target,
            },
        )

    def map_external_status_to_defect_status(self, external_status: str) -> DefectStatus | None:
        """翻译远端状态（例如 webhook 载荷里的 ``"closed"``）。"""
        return self._status_map.external_to_defect(external_status)

    async def add_issue_comment(self, external_key: str, comment: str) -> None:
        """在已有 issue 上追加一条自由格式评论。

        为 M1d-9 的 ``sync_external`` 流程而暴露：它会把 Divine 侧的回链投进 GitHub issue 线程。
        """
        issue_number = _parse_issue_number(external_key)
        await self._invoke(
            "add_issue_comment",
            {
                "owner": self._owner,
                "repo": self._repo,
                "issue_number": issue_number,
                "body": comment,
            },
        )

    # ---- 线载荷规范化 ----------------------------------------------

    def _to_external_issue(self, raw: dict[str, object]) -> ExternalIssue:
        """把 github-mcp 的 ``issue_write`` 载荷规范化为 :class:`ExternalIssue`。

        该 Go 二进制原样暴露 GitHub REST 响应——我们防御性地读取 ``number``（issue 编号）、``node_id``（graphql id）、``html_url`` 与 ``state``，因为对一个 ``v1.x`` 二进制而言，上游版本间的 schema 漂移是真实风险。
        """
        number_value = raw.get("number")
        if number_value is None:
            raise AdapterRemoteError("github-mcp issue_write response missing 'number'")
        external_key = f"#{number_value}"
        external_id_value = raw.get("node_id")
        external_id = (
            str(external_id_value) if isinstance(external_id_value, str) else str(number_value)
        )
        html_url = raw.get("html_url")
        if not isinstance(html_url, str) or not html_url:
            html_url = f"https://github.com/{self._owner}/{self._repo}/issues/{number_value}"
        state = raw.get("state")
        external_status = state if isinstance(state, str) else "open"
        return ExternalIssue(
            external_id=external_id,
            external_key=external_key,
            external_url=html_url,
            external_status=external_status,
            raw_payload=raw,
        )


def _parse_issue_number(external_key: str) -> int:
    """把 ``"#42"`` / ``"42"`` 强制成 GitHub 期望的整数。"""
    raw = external_key.lstrip("#").strip()
    try:
        return int(raw)
    except ValueError as exc:
        raise AdapterRemoteError(
            f"external_key {external_key!r} is not a GitHub issue number"
        ) from exc


def _merge_labels(extra: list[str], severity: Severity) -> list[str]:
    """为一次创建 / 更新调用构建规范的标签集合。

    始终包含 ``divine``（来源）与严重级别派生标签。调用方提供的 ``extra`` 会并入、按不区分大小写去重并排序，使线载荷在重试间保持确定。
    """
    base = {_DIVINE_LABEL, _severity_label(severity)}
    for label in extra:
        cleaned = label.strip()
        if cleaned:
            base.add(cleaned)
    return sorted(base)
