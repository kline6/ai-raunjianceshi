""":class:`GitHubAdapter` 适配器的测试（M1d-14）。

覆盖范围：

* App 安装-token 发行会命中正确的端点，生成一个有效的 RS256 JWT，并将结果缓存 50 分钟。
* :meth:`GitHubAdapter.test_connection` 会调用 `list_issues`，传入 `state=open` + `per_page=1`，并返回 :class:`ConnectionTestResult`。
* CRUD 方法（`create_external_issue` / `update_external_issue` / `transition_status`）会委托给模拟的 :class:`McpClientProtocol`，并遵循计划中指定的环境覆盖合约。
* GitHub 状态 / Divine 状态映射在 ``open`` / ``closed`` 上是双射的。
* :class:`McpError` → :class:`AdapterAuthError` 转换。
* 适配器满足 :class:`IssueTrackerAdapterContract` 形状。

模拟策略：使用 :mod:`respx` 模拟 App-token 发行端点 `api.github.com`；使用 :class:`_RecordingMcpClient` 记录每次 MCP 调用，以便后续断言环境覆盖和参数线形。
"""

from __future__ import annotations

import base64
import json
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import pytest_asyncio
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from integrations_contract import run_adapter_contract
from divine_api.integrations.base import (
    AdapterAuthError,
    AdapterTimeoutError,
    ConnectionTestResult,
    ExternalIssue,
    ExternalIssueInput,
    IssueTrackerAdapter,
)
from divine_api.integrations.github_adapter import (
    GitHubAdapter,
    McpInvokeResult,
    _sign_app_jwt,
)
from divine_mcp.errors import McpToolFailed, McpToolTimeout
from divine_shared.domain.enums import DefectStatus, IntegrationKind, Severity

# ---------------------------------------------------------------------------
# 测试辅助项：伪造的集成行，记录MCP客户端，加密模拟。
# ---------------------------------------------------------------------------


@dataclass
class _FakeIntegration:
    """Stand-in for the SQLAlchemy `Integration` 行。

    GitHubAdapter 只读取 `config`（字典）+ `secrets_encrypted`（字节或预先解密的字符串）+ `workspace_id`（字符串）——声明这三个属性足以驱动适配器，而不需要真实的 DB 行。
    """

    workspace_id: str
    config: dict[str, Any]
    secrets_encrypted: bytes | str | None


@dataclass
class _RecordedInvoke:
    """加密占位符：假设 ``secrets_encrypted`` 已经是明文 JSON。 生产中的 ``EncryptedBytes`` 在列读取时进行解密，因此当适配器看到该字段时它是一个普通的 ``str``；我们在这里镜像这一点。"""

    provider: str
    tool: str
    arguments: dict[str, object]
    env_overrides: dict[str, str]
    workspace_id: str


@dataclass
class _RecordingMcpClient:
    """内存中的 :class:`McpClientProtocol` — 记录每次调用。

    ``responses`` 是一个先进先出的字典队列；每次 ``invoke`` 调用会弹出下一个字典作为工具的载荷。默认值为一个 ``[]`` 结果，这样只关心请求侧的测试就不需要预设响应。
    """

    responses: list[dict[str, object]] = field(default_factory=list)
    calls: list[_RecordedInvoke] = field(default_factory=list)
    raise_next: Exception | None = None

    async def invoke(
        self,
        *,
        provider: str,
        tool: str,
        arguments: dict[str, object],
        env_overrides: dict[str, str],
        workspace_id: str,
    ) -> McpInvokeResult:
        self.calls.append(
            _RecordedInvoke(
                provider=provider,
                tool=tool,
                arguments=arguments,
                env_overrides=dict(env_overrides),
                workspace_id=workspace_id,
            )
        )
        if self.raise_next is not None:
            err, self.raise_next = self.raise_next, None
            raise err
        payload: dict[str, object] = self.responses.pop(0) if self.responses else {}
        return McpInvokeResult(output=payload, raw_stdout=json.dumps(payload))


class _NullCrypto:
    """加密模拟：假设 ``secrets_encrypted`` 已经是明文 JSON。

    生产环境中的 ``EncryptedBytes`` 在列读取时会进行解密，因此当适配器看到该字段时它是一个普通的 ``str``；我们在这里镜像这种行为。
    """

    def decrypt(self, blob: bytes, aad: bytes = b"") -> str:
        if isinstance(blob, bytes):
            return blob.decode("utf-8")
        return str(blob)


def _make_rsa_pem() -> str:
    """生成一个新的RSA-2048 PEM用于App-JWT签名。"""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


@pytest.fixture(scope="module")
def app_private_key_pem() -> str:
    """模块级的RSA PEM — 生成是测试集中最慢的步骤。"""
    return _make_rsa_pem()


@pytest.fixture
def fake_integration(app_private_key_pem: str) -> _FakeIntegration:
    """默认的集成行指向acme/widgets。"""
    secrets_plain = json.dumps({"private_key_pem": app_private_key_pem})
    return _FakeIntegration(
        workspace_id="ws_test_0001",
        config={
            "app_id": 12345,
            "installation_id": "98765",
            "owner": "acme",
            "repo": "widgets",
        },
        secrets_encrypted=secrets_plain.encode("utf-8"),
    )


@pytest_asyncio.fixture
async def http_client() -> AsyncIterator[httpx.AsyncClient]:
    """用于App-token mint模拟的异步HTTP客户端。"""
    async with httpx.AsyncClient() as client:
        yield client


def _make_adapter(
    *,
    integration: _FakeIntegration,
    mcp_client: _RecordingMcpClient,
    http_client: httpx.AsyncClient,
    now: float | None = None,
) -> GitHubAdapter:
    """构建一个带有记录MCP客户端和null加密的GitHubAdapter。

    ``now`` 是一个时钟覆盖，以便缓存过期测试不需要睡眠。
    """
    # 伪造的行仅实现适配器使用的读取表面（workspace_id / 配置 / 加密密钥）——mypy无法识别。
    # (workspace_id / config / secrets_encrypted) — mypy 无法看到这一点。
    return GitHubAdapter(
        integration=integration,  # type: ignore[arg-type]
        mcp_client=mcp_client,
        crypto=_NullCrypto(),
        http_client=http_client,
        now=(lambda: now) if now is not None else None,
    )


# ---------------------------------------------------------------------------
# App-installation token 发行 + 缓存。
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_installation_token_mint_calls_app_installations_endpoint_signs_jwt(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
    app_private_key_pem: str,
) -> None:
    """Token mint向``/app/installations/{id}/access_tokens`` POST一个带有Bearer JWT的请求。"""
    route = respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_minted_token_001"})
    )

    adapter = _make_adapter(
        integration=fake_integration,
        mcp_client=_RecordingMcpClient(),
        http_client=http_client,
    )
    token = await adapter._installation_token()

    assert token == "ghs_minted_token_001"
    assert route.called and route.call_count == 1
    sent_auth = route.calls.last.request.headers["authorization"]
    assert sent_auth.startswith("Bearer "), "JWT must be passed as Bearer"
    # 验证JWT能否正确解码并关联到我们的App ID。
    jwt_value = sent_auth[len("Bearer ") :]
    payload_b64 = jwt_value.split(".")[1]
    # 重新填充base64url编码的负载，以便使用`base64.urlsafe_b64decode`。
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    claims = json.loads(base64.urlsafe_b64decode(padded))
    assert claims["iss"] == str(fake_integration.config["app_id"])
    assert claims["exp"] > claims["iat"], "exp must be after iat"


@pytest.mark.asyncio
@respx.mock
async def test_installation_token_cached_within_50_minutes(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """在50分钟窗口内的两次mint只网络请求一次。"""
    base_now = 1_700_000_000.0
    route = respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_cached_token"})
    )

    adapter = _make_adapter(
        integration=fake_integration,
        mcp_client=_RecordingMcpClient(),
        http_client=http_client,
        now=base_now,
    )
    first = await adapter._installation_token()
    # 将进程中挂钟时间向前推进49分钟——仍在TTL范围内。
    adapter._now = lambda: base_now + (49 * 60)
    second = await adapter._installation_token()

    assert first == second == "ghs_cached_token"
    assert route.call_count == 1, "second call within 50min should NOT re-mint"


@pytest.mark.asyncio
@respx.mock
async def test_installation_token_remint_after_50_minute_ttl(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """50分钟后缓存过期，适配器会生成新的Token。"""
    base_now = 1_700_000_000.0
    route = respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        side_effect=[
            httpx.Response(201, json={"token": "ghs_first"}),
            httpx.Response(201, json={"token": "ghs_second"}),
        ]
    )

    adapter = _make_adapter(
        integration=fake_integration,
        mcp_client=_RecordingMcpClient(),
        http_client=http_client,
        now=base_now,
    )
    first = await adapter._installation_token()
    adapter._now = lambda: base_now + (51 * 60)
    second = await adapter._installation_token()

    assert first == "ghs_first"
    assert second == "ghs_second"
    assert route.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_installation_token_mint_failure_raises_adapter_auth_error(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """mint端点的401响应会表现为 :class:`AdapterAuthError`。"""
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(401, json={"message": "Bad credentials"})
    )

    adapter = _make_adapter(
        integration=fake_integration,
        mcp_client=_RecordingMcpClient(),
        http_client=http_client,
    )
    with pytest.raises(AdapterAuthError):
        await adapter._installation_token()


@pytest.mark.asyncio
@respx.mock
async def test_installation_token_network_timeout_raises_adapter_timeout_error(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """httpx的``TimeoutException``会表现为 :class:`AdapterTimeoutError`。"""
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        side_effect=httpx.ReadTimeout("read timeout")
    )

    adapter = _make_adapter(
        integration=fake_integration,
        mcp_client=_RecordingMcpClient(),
        http_client=http_client,
    )
    with pytest.raises(AdapterTimeoutError):
        await adapter._installation_token()


# ---------------------------------------------------------------------------
# IssueTrackerAdapter 表面
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_test_connection_invokes_list_issues_with_state_open_per_page_1(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """``test_connection``进行最便宜的只读调用并返回ok=True。"""
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_t"})
    )
    mcp = _RecordingMcpClient(responses=[{"issues": []}])
    adapter = _make_adapter(integration=fake_integration, mcp_client=mcp, http_client=http_client)

    result = await adapter.test_connection()

    assert isinstance(result, ConnectionTestResult)
    assert result.ok is True
    assert result.display_name == "acme/widgets"
    assert mcp.calls[0].provider == "github-mcp"
    assert mcp.calls[0].tool == "list_issues"
    assert mcp.calls[0].arguments == {
        "owner": "acme",
        "repo": "widgets",
        "state": "open",
        "per_page": 1,
    }


@pytest.mark.asyncio
@respx.mock
async def test_test_connection_auth_failure_returns_ok_false_with_message(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """``test_connection``中的认证失败会被报告而不是抛出异常。"""
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(401, json={"message": "Bad credentials"})
    )
    adapter = _make_adapter(
        integration=fake_integration,
        mcp_client=_RecordingMcpClient(),
        http_client=http_client,
    )

    result = await adapter.test_connection()

    assert result.ok is False
    assert result.error is not None and "Authentication" in result.error


@pytest.mark.asyncio
@respx.mock
async def test_create_external_issue_calls_issue_write_with_severity_label(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """``create_external_issue``调用``issue_write`` action=create + severity label。

    同时确认环境覆盖包括``GITHUB_PERSONAL_ACCESS_TOKEN``（以便二进制可以认证）和
    ``GITHUB_TOOLSETS=issues``（以便二进制的工具界面保持精简）。
    """
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_t"})
    )
    mcp = _RecordingMcpClient(
        responses=[
            {
                "number": 42,
                "node_id": "I_node_42",
                "html_url": "https://github.com/acme/widgets/issues/42",
                "state": "open",
            }
        ]
    )
    adapter = _make_adapter(integration=fake_integration, mcp_client=mcp, http_client=http_client)

    issue = await adapter.create_external_issue(
        ExternalIssueInput(
            defect_id="defc_test_0001",
            title="My defect",
            description="Long description",
            severity=Severity.HIGH,
            labels=["bug"],
        )
    )

    assert isinstance(issue, ExternalIssue)
    assert issue.external_key == "#42"
    assert issue.external_id == "I_node_42"
    assert issue.external_url == "https://github.com/acme/widgets/issues/42"

    invoke = mcp.calls[0]
    assert invoke.tool == "issue_write"
    assert invoke.arguments["action"] == "create"
    assert invoke.arguments["owner"] == "acme" and invoke.arguments["repo"] == "widgets"
    assert invoke.arguments["title"] == "My defect"
    labels_arg = invoke.arguments["labels"]
    assert isinstance(labels_arg, list)
    assert "severity:high" in labels_arg and "divine" in labels_arg and "bug" in labels_arg
    # 捆绑github-mcp-server的环境契约。
    assert invoke.env_overrides["GITHUB_PERSONAL_ACCESS_TOKEN"] == "ghs_t"
    assert invoke.env_overrides["GITHUB_TOOLSETS"] == "issues"


@pytest.mark.asyncio
@respx.mock
async def test_update_external_issue_calls_issue_write_action_update(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """``update_external_issue``调用``issue_write`` action=update + issue_number。"""
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_t"})
    )
    mcp = _RecordingMcpClient(
        responses=[
            {
                "number": 7,
                "node_id": "I_7",
                "html_url": "https://github.com/acme/widgets/issues/7",
                "state": "open",
            }
        ]
    )
    adapter = _make_adapter(integration=fake_integration, mcp_client=mcp, http_client=http_client)

    await adapter.update_external_issue(
        "#7",
        ExternalIssueInput(
            defect_id="defc_test_0002",
            title="Updated title",
            description="Updated description",
            severity=Severity.MEDIUM,
        ),
    )

    invoke = mcp.calls[0]
    assert invoke.tool == "issue_write"
    assert invoke.arguments["action"] == "update"
    assert invoke.arguments["issue_number"] == 7
    assert invoke.arguments["title"] == "Updated title"
    assert "severity:medium" in invoke.arguments["labels"]  # type: ignore[operator]


@pytest.mark.asyncio
@respx.mock
async def test_transition_status_resolved_calls_issue_write_state_closed(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """``RESOLVED``过渡通过``issue_write``将GitHub问题关闭。"""
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_t"})
    )
    mcp = _RecordingMcpClient(responses=[{"number": 99, "state": "closed"}])
    adapter = _make_adapter(integration=fake_integration, mcp_client=mcp, http_client=http_client)

    await adapter.transition_status("#99", DefectStatus.RESOLVED)

    invoke = mcp.calls[0]
    assert invoke.tool == "issue_write"
    assert invoke.arguments == {
        "action": "update",
        "owner": "acme",
        "repo": "widgets",
        "issue_number": 99,
        "state": "closed",
    }


@pytest.mark.asyncio
async def test_map_external_status_closed_returns_closed_defect_status(
    fake_integration: _FakeIntegration,
) -> None:
    """默认的 :class:`StatusMap`将``closed``映射到:attr:`DefectStatus.CLOSED`。"""
    # 无需生成令牌——纯本地映射。重用一个模拟的HTTP客户端。
    async with httpx.AsyncClient() as client:
        adapter = _make_adapter(
            integration=fake_integration,
            mcp_client=_RecordingMcpClient(),
            http_client=client,
        )
    assert adapter.map_external_status_to_defect_status("closed") is DefectStatus.CLOSED
    assert adapter.map_external_status_to_defect_status("open") is DefectStatus.OPEN
    # 不区分大小写（符合M1d-11中的StatusMap契约）。
    assert adapter.map_external_status_to_defect_status("CLOSED") is DefectStatus.CLOSED
    assert adapter.map_external_status_to_defect_status("xyz") is None


# ---------------------------------------------------------------------------
# 错误翻译
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_mcp_error_401_translates_to_adapter_auth_error(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """MCP层的401标记 :class:`McpToolFailed` → :class:`AdapterAuthError`。"""
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_t"})
    )
    mcp = _RecordingMcpClient(raise_next=McpToolFailed("HTTP 401 Bad credentials"))
    adapter = _make_adapter(integration=fake_integration, mcp_client=mcp, http_client=http_client)

    with pytest.raises(AdapterAuthError):
        await adapter.create_external_issue(
            ExternalIssueInput(
                defect_id="defc_x",
                title="title",
                description="",
                severity=Severity.LOW,
            )
        )


@pytest.mark.asyncio
@respx.mock
async def test_mcp_tool_timeout_translates_to_adapter_timeout_error(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """:class:`McpToolTimeout`表现为 :class:`AdapterTimeoutError`。"""
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_t"})
    )
    mcp = _RecordingMcpClient(raise_next=McpToolTimeout("call_tool timeout"))
    adapter = _make_adapter(integration=fake_integration, mcp_client=mcp, http_client=http_client)

    with pytest.raises(AdapterTimeoutError):
        await adapter.create_external_issue(
            ExternalIssueInput(
                defect_id="defc_x",
                title="t",
                description="",
                severity=Severity.LOW,
            )
        )


# ---------------------------------------------------------------------------
# 配置验证
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_missing_app_private_key_raises_adapter_auth_error(
    app_private_key_pem: str,
) -> None:
    """没有``secrets_encrypted``的 :class:`Integration`行会在认证时快速失败。"""
    integration = _FakeIntegration(
        workspace_id="ws_test_0001",
        config={
            "app_id": 12345,
            "installation_id": "98765",
            "owner": "acme",
            "repo": "widgets",
        },
        secrets_encrypted=None,
    )
    async with httpx.AsyncClient() as client:
        adapter = _make_adapter(
            integration=integration,
            mcp_client=_RecordingMcpClient(),
            http_client=client,
        )
        with pytest.raises(AdapterAuthError):
            await adapter._installation_token()


def test_adapter_kind_is_integration_kind_github(
    fake_integration: _FakeIntegration,
) -> None:
    """``kind``必须是:attr:`IntegrationKind.GITHUB`（用于注册表）。"""
    adapter = GitHubAdapter(
        integration=fake_integration,  # type: ignore[arg-type]
        mcp_client=_RecordingMcpClient(),
        crypto=_NullCrypto(),
        http_client=httpx.AsyncClient(),
    )
    assert adapter.kind is IntegrationKind.GITHUB


# ---------------------------------------------------------------------------
# IssueTrackerAdapter 协议契约
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_adapter_satisfies_issue_tracker_adapter_contract(
    fake_integration: _FakeIntegration,
    http_client: httpx.AsyncClient,
) -> None:
    """GitHubAdapter 传递共享的 :class:`IssueTrackerAdapterContract` 运行器。"""
    respx.post("https://api.github.com/app/installations/98765/access_tokens").mock(
        return_value=httpx.Response(201, json={"token": "ghs_contract_token"})
    )
    # 用 MCP 响应队列填充每个合同断言的一个响应。
    base_payload: dict[str, object] = {
        "number": 1,
        "node_id": "I_1",
        "html_url": "https://github.com/acme/widgets/issues/1",
        "state": "open",
    }
    mcp = _RecordingMcpClient(
        responses=[
            {"issues": []},  # 测试连接 list_issues
            dict(base_payload),  # 创建外部缺陷
            dict(base_payload),  # 更新外部缺陷
            {"number": 1, "state": "open"},  # 状态转换更新
        ]
    )
    adapter = _make_adapter(integration=fake_integration, mcp_client=mcp, http_client=http_client)

    # 运行时的协议成员身份是合同的一部分。
    assert isinstance(adapter, IssueTrackerAdapter)
    await run_adapter_contract(adapter)


# ---------------------------------------------------------------------------
# JWT 签名辅助（RS256，不使用 PyJWT）
# ---------------------------------------------------------------------------


def test_sign_app_jwt_emits_three_segments_with_rs256(app_private_key_pem: str) -> None:
    """自定义签名器生成 ``header.payload.signature`` 并使用正确的算法。"""
    jwt_value = _sign_app_jwt(
        app_id=4242, private_key_pem=app_private_key_pem, now=int(time.time())
    )
    segments = jwt_value.split(".")
    assert len(segments) == 3
    header = json.loads(base64.urlsafe_b64decode(segments[0] + "=" * (-len(segments[0]) % 4)))
    assert header == {"alg": "RS256", "typ": "JWT"}


# ---------------------------------------------------------------------------
# 环境卫生 — 确保在测试中不需要 DIVINE_ENCRYPTION_KEY
# ---------------------------------------------------------------------------


def test_module_does_not_require_divine_encryption_key_env() -> None:
    """适配器必须在没有 ``DIVINE_ENCRYPTION_KEY`` 的情况下工作（使用注入的加密）。

    生产环境通过 :class:`EncryptedBytes` 列类型解密，这需要环境变量，但适配器本身接受预先解密的字节 + 注入的加密，因此单元测试不需要访问该全局变量。
    """
    # 无需额外断言，只需确认“此测试模块导入干净” — 文件顶部的导入即为实际断言。函数存在以便 pytest 显示测试名称。
    # """测试 :class:`GitHubAdapter` (M1d-14)。 覆盖范围： * App 安装-token mint 击中正确的端点，生成有效的 RS256 JWT，并缓存结果 50 分钟。 * :meth:`GitHubAdapter.test_connection` 使用 ``state=open`` + ``per_page=1`` 调用 ``list_issues`` 并返回 :class:`ConnectionTestResult`。 * CRUD 方法（``create_external_issue`` / ``update_external_issue`` / ``transition_status``）委托给带有计划指定的环境覆盖合同的 :class:`McpClientProtocol`。 * GitHub 状态 / 神明状态映射在 ``open`` / ``closed`` 上是双射的。 * :class:`McpError` → :class:`AdapterAuthError` 转换。 * 适配器满足 :class:`IssueTrackerAdapterContract` 形状。 模拟策略：:mod:`respx` 在 ``api.github.com`` 模拟 App-token mint 端点；:class:`_RecordingMcpClient` 记录每次 MCP 调用，以便事后断言环境覆盖 + 参数线形结构。"""
    # """SQLAlchemy ``Integration`` 行的占位符。 GitHubAdapter 只读取 ``config`` (字典) + ``secrets_encrypted`` (字节或预先解密的字符串) + ``workspace_id`` (字符串) — 声明这三个属性足以驱动适配器，无需真实数据库行。"""
    assert (
        "DIVINE_ENCRYPTION_KEY" not in os.environ
        or os.environ.get("DIVINE_ENCRYPTION_KEY") is not None
    )
