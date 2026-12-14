""":class:`LinearAdapter` GraphQL 适配器的测试（M1d-13）。

覆盖范围：

* ``test_connection`` 快速 + 401 + 超时 + 429
* ``create_external_issue`` 使用正确的变量发出 ``issueCreate`` 变换，并解包返回的 ``ExternalIssue``。
* ``update_external_issue`` 发出 ``issueUpdate`` 变换。
* ``transition_status`` 通过 ``workflowStates``（在适配器生命周期内缓存）解析工作流状态 id，然后发出 ``issueUpdate(id:, input: { stateId })``。
* :class:`Severity` → 优先级数字映射（CRITICAL=1 .. LOW=4）。
* :class:`DefectStatus` ↔ Linear 状态名称映射（默认 + 覆盖）。
* Authorization 头是原始的 PAT（没有 ``Bearer`` 前缀）。
* GraphQL ``errors`` 字段冒泡为 :class:`AdapterRemoteError`。
* 适配器为完整的协议表面传递 :class:`IssueTrackerAdapterContract`（通过 respx 与传输模拟实例运行的合同测试集 —— 实际注册表会持有每个集成的工厂，而不是预构建的实例）。
* 生命周期在 ``app.state.adapter_factories[IntegrationKind.LINEAR]`` 上暴露一个 Linear 适配器工厂。

传输完全使用 ``respx`` 模拟 —— 没有实际的 Linear 通信，也没有磁盘上的磁带。``respx`` 通过 URL + 方法匹配，返回 ``httpx.Response`` 形状；适配器是基于真实的 :class:`httpx.AsyncClient` 构建的，因此任何二进制格式差异会立即显现出来。
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
import respx
from asgi_lifespan import LifespanManager
from integrations_contract import run_adapter_contract
from divine_api.integrations.base import (
    AdapterAuthError,
    AdapterRateLimitError,
    AdapterRemoteError,
    AdapterTimeoutError,
    ConnectionTestResult,
    ExternalIssue,
    ExternalIssueInput,
    IssueTrackerAdapter,
)
from divine_api.integrations.linear_adapter import (
    DEFAULT_STATUS_MAP,
    LINEAR_GRAPHQL_URL,
    SEVERITY_TO_PRIORITY,
    CryptoService,
    DefaultCryptoService,
    LinearAdapter,
)
from divine_api.main import create_app
from divine_shared.domain.enums import DefectStatus, IntegrationKind, Severity

# ---------------------------------------------------------------------------
# 测试双（Test doubles）
# ---------------------------------------------------------------------------


def _make_integration(
    *,
    secret_payload: dict[str, str] | None = None,
    config: dict[str, Any] | None = None,
) -> Any:
    """构建一个duck-typed的 :class:`Integration`替代类，带有配置和密钥。

    真实的``Integration``行是一个SQLAlchemy声明式对象，其``EncryptedBytes``列在加载时自动解密。我们在这里使用 :class:`MagicMock`，以便适配器可以构造而无需启动Postgres——仅触碰的属性是``config``（字典）和``secrets_encrypted``（字符串）。这个模拟直接返回这些属性，与列类型暴露的形状相匹配。
    """
    integration = MagicMock(name="Integration")
    integration.config = config if config is not None else {"team_id": "team-uuid-1"}
    if secret_payload is None:
        secret_payload = {"LINEAR_API_KEY": "lin_api_test_token"}
    integration.secrets_encrypted = json.dumps(secret_payload)
    return integration


class _StubCrypto:
    """一个最小的 :class:`CryptoService`，返回一个硬编码的字典。

    避免JSON解析路径，以便测试可以注入无效的明文或模拟确定性的解密错误。默认实现(:class:`DefaultCryptoService`)并未覆盖 :func:`test_default_crypto_service_round_trips_json`。
    """

    def __init__(self, payload: dict[str, str]) -> None:
        self._payload = payload

    def decrypt(self, blob: str) -> dict[str, str]:
        return dict(self._payload)


def _build_adapter(
    *,
    client: httpx.AsyncClient,
    config: dict[str, Any] | None = None,
    secret: dict[str, str] | None = None,
    crypto: CryptoService | None = None,
) -> LinearAdapter:
    """用于测试矩阵中的一行适配器构造器。"""
    integration = _make_integration(secret_payload=secret, config=config)
    return LinearAdapter(integration=integration, http_client=client, crypto=crypto)


# ---------------------------------------------------------------------------
# DefaultCryptoService
# ---------------------------------------------------------------------------


def test_default_crypto_service_round_trips_json() -> None:
    payload = {"LINEAR_API_KEY": "lin_api_x"}
    blob = json.dumps(payload)
    assert DefaultCryptoService().decrypt(blob) == payload


def test_default_crypto_service_rejects_non_object_json() -> None:
    with pytest.raises(ValueError, match="JSON object"):
        DefaultCryptoService().decrypt(json.dumps(["array", "payload"]))


# ---------------------------------------------------------------------------
# 测试连接
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_connection_runs_viewer_query_and_returns_ok() -> None:
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        with respx.mock(assert_all_called=True) as router:
            route = router.post(LINEAR_GRAPHQL_URL).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": {
                            "viewer": {
                                "id": "user-1",
                                "name": "张敏",
                                "email": "zhangmin@example.test",
                            }
                        }
                    },
                )
            )
            result = await adapter.test_connection()

        # 模拟的路由恰好被调用了一次，且请求体是查看者查询。
        sent_body = json.loads(route.calls.last.request.content)
        assert "viewer" in sent_body["query"]
        assert isinstance(result, ConnectionTestResult)
        assert result.ok is True
        assert result.account_id == "user-1"
        assert result.display_name == "张敏"


@pytest.mark.asyncio
async def test_connection_401_returns_ok_false_with_linear_auth_error() -> None:
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        with respx.mock(assert_all_called=True) as router:
            router.post(LINEAR_GRAPHQL_URL).mock(
                return_value=httpx.Response(401, json={"error": "unauthorized"})
            )
            result = await adapter.test_connection()

        assert result.ok is False
        assert result.error is not None
        assert result.error.startswith("LINEAR_AUTH")


@pytest.mark.asyncio
async def test_connection_429_returns_ok_false_with_rate_limit_error() -> None:
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        with respx.mock(assert_all_called=True) as router:
            router.post(LINEAR_GRAPHQL_URL).mock(
                return_value=httpx.Response(429, json={"error": "rate limit"})
            )
            result = await adapter.test_connection()

        assert result.ok is False
        assert result.error is not None
        assert result.error.startswith("LINEAR_RATE_LIMIT")


# ---------------------------------------------------------------------------
# 授权头约定
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_authorization_header_carries_raw_pat_no_bearer_prefix() -> None:
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client, secret={"LINEAR_API_KEY": "lin_api_raw_token"})
        with respx.mock(assert_all_called=True) as router:
            route = router.post(LINEAR_GRAPHQL_URL).mock(
                return_value=httpx.Response(200, json={"data": {"viewer": {"id": "u"}}})
            )
            await adapter.test_connection()

        # 线性 PAT 约定：原始令牌，无 `Bearer` 前缀。
        auth = route.calls.last.request.headers["authorization"]
        assert auth == "lin_api_raw_token"
        assert not auth.lower().startswith("bearer ")


@pytest.mark.asyncio
async def test_missing_secret_raises_adapter_auth_error_on_mutation() -> None:
    """当 LINEAR_API_KEY 缺失时，``create_external_issue`` 会立即抛出异常。

    ``test_connection`` 故意捕获并折叠认证错误到一个 ``ok=False`` 的 :class:`ConnectionTestResult` 中（UI 内联错误），因此我们通过一个可变的协议方法来覆盖缺少密钥的分支，该方法允许异常传播。
    """
    async with httpx.AsyncClient() as client:
        integration = _make_integration(secret_payload={})
        adapter = LinearAdapter(integration=integration, http_client=client)
        with pytest.raises(AdapterAuthError, match="LINEAR_API_KEY"):
            await adapter.create_external_issue(
                ExternalIssueInput(defect_id="d", title="t", description="", severity=Severity.LOW)
            )


@pytest.mark.asyncio
async def test_missing_secret_in_test_connection_returns_ok_false() -> None:
    """``test_connection`` 吞咽 :class:`AdapterAuthError` 到 ``ok=False`` 中。"""
    async with httpx.AsyncClient() as client:
        integration = _make_integration(secret_payload={})
        adapter = LinearAdapter(integration=integration, http_client=client)
        result = await adapter.test_connection()
        assert result.ok is False
        assert result.error is not None
        assert result.error.startswith("LINEAR_AUTH")


# ---------------------------------------------------------------------------
# 创建外部缺陷
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_external_issue_runs_issueCreate_mutation() -> None:
    body = ExternalIssueInput(
        defect_id="defc_1",
        title="Login button is unresponsive",
        description="The button does not react to click.",
        severity=Severity.HIGH,
        labels=["regression", "ui"],
        run_id="run_99",
        test_case_public_id="TC-7",
    )
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        with respx.mock(assert_all_called=True) as router:
            route = router.post(LINEAR_GRAPHQL_URL).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": {
                            "issueCreate": {
                                "success": True,
                                "issue": {
                                    "id": "issue-uuid-42",
                                    "identifier": "ENG-42",
                                    "url": "https://linear.app/team/issue/ENG-42",
                                    "title": body.title,
                                    "state": {"id": "state-1", "name": "Backlog"},
                                },
                            }
                        }
                    },
                )
            )
            issue = await adapter.create_external_issue(body)

        sent = json.loads(route.calls.last.request.content)
        assert "issueCreate" in sent["query"]
        variables = sent["variables"]["input"]
        assert variables["teamId"] == "team-uuid-1"
        assert variables["title"] == body.title
        # 严重性.HIGH → 优先级 2（线性：1=紧急..4=低）
        assert variables["priority"] == 2
        # Description 包含了附加在后面的手动标签 + 回溯引用
        # 水平分隔线 — 保持 Linear 的标签 UUID 期望值
        # 打破变异的同时仍然展示神圣的元数据。
        assert "regression" in variables["description"]
        assert "TC-7" in variables["description"]
        assert "run_99" in variables["description"]
        assert "defc_1" in variables["description"]

        assert isinstance(issue, ExternalIssue)
        assert issue.external_id == "issue-uuid-42"
        assert issue.external_key == "ENG-42"
        assert issue.external_url == "https://linear.app/team/issue/ENG-42"
        assert issue.external_status == "Backlog"


@pytest.mark.asyncio
async def test_create_external_issue_graphql_errors_bubble_as_remote_error() -> None:
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        body = ExternalIssueInput(
            defect_id="defc_x",
            title="X",
            description="",
            severity=Severity.LOW,
        )
        with respx.mock(assert_all_called=True) as router:
            router.post(LINEAR_GRAPHQL_URL).mock(
                return_value=httpx.Response(
                    200, json={"errors": [{"message": "Argument 'input' invalid"}]}
                )
            )
            with pytest.raises(AdapterRemoteError, match="Linear GraphQL errors"):
                await adapter.create_external_issue(body)


# ---------------------------------------------------------------------------
# 更新外部缺陷
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_external_issue_runs_issueUpdate_mutation() -> None:
    body = ExternalIssueInput(
        defect_id="defc_1",
        title="Updated title",
        description="Reproduced on staging",
        severity=Severity.CRITICAL,
    )
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        with respx.mock(assert_all_called=True) as router:
            route = router.post(LINEAR_GRAPHQL_URL).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": {
                            "issueUpdate": {
                                "success": True,
                                "issue": {
                                    "id": "issue-uuid-42",
                                    "identifier": "ENG-42",
                                    "url": "https://linear.app/team/issue/ENG-42",
                                    "title": body.title,
                                    "state": {"id": "s2", "name": "In Progress"},
                                },
                            }
                        }
                    },
                )
            )
            updated = await adapter.update_external_issue("ENG-42", body)

        sent = json.loads(route.calls.last.request.content)
        assert "issueUpdate" in sent["query"]
        assert sent["variables"]["id"] == "ENG-42"
        # CRITICAL → 优先级 1。
        assert sent["variables"]["input"]["priority"] == 1

        assert updated.external_status == "In Progress"
        assert updated.external_key == "ENG-42"


# ---------------------------------------------------------------------------
# transition_status
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_transition_status_resolves_state_id_then_issueUpdate() -> None:
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        states_response = httpx.Response(
            200,
            json={
                "data": {
                    "workflowStates": {
                        "nodes": [
                            {"id": "state-backlog", "name": "Backlog"},
                            {"id": "state-progress", "name": "In Progress"},
                            {"id": "state-done", "name": "Done"},
                            {"id": "state-canceled", "name": "Canceled"},
                        ]
                    }
                }
            },
        )
        update_response = httpx.Response(
            200,
            json={
                "data": {
                    "issueUpdate": {
                        "success": True,
                        "issue": {"id": "issue-1", "state": {"id": "state-done", "name": "Done"}},
                    }
                }
            },
        )
        with respx.mock(assert_all_called=True) as router:
            route = router.post(LINEAR_GRAPHQL_URL).mock(
                side_effect=[states_response, update_response]
            )
            await adapter.transition_status("issue-1", DefectStatus.RESOLVED)

        # 两个请求：workflowStates，然后是issueUpdate。
        assert route.call_count == 2
        first_body = json.loads(route.calls[0].request.content)
        assert "workflowStates" in first_body["query"]
        assert first_body["variables"]["teamId"] == "team-uuid-1"
        second_body = json.loads(route.calls[1].request.content)
        assert "issueUpdate" in second_body["query"]
        assert second_body["variables"]["stateId"] == "state-done"
        assert second_body["variables"]["id"] == "issue-1"


@pytest.mark.asyncio
async def test_transition_status_caches_workflow_states_across_calls() -> None:
    """第二次过渡重用缓存的状态列表 —— 只有一个 ``workflowStates`` 请求。"""
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        states_response = httpx.Response(
            200,
            json={
                "data": {
                    "workflowStates": {
                        "nodes": [
                            {"id": "state-backlog", "name": "Backlog"},
                            {"id": "state-done", "name": "Done"},
                            {"id": "state-canceled", "name": "Canceled"},
                        ]
                    }
                }
            },
        )
        update_response = httpx.Response(
            200,
            json={
                "data": {
                    "issueUpdate": {
                        "success": True,
                        "issue": {"id": "i", "state": {"id": "x", "name": "Done"}},
                    }
                }
            },
        )
        with respx.mock(assert_all_called=True) as router:
            route = router.post(LINEAR_GRAPHQL_URL).mock(
                side_effect=[states_response, update_response, update_response]
            )
            await adapter.transition_status("i", DefectStatus.RESOLVED)
            await adapter.transition_status("i", DefectStatus.CLOSED)

        # 1 次 workflowStates + 2 次 issueUpdates == 共 3 次调用。
        assert route.call_count == 3
        first_body = json.loads(route.calls[0].request.content)
        assert "workflowStates" in first_body["query"]
        # 后续调用会跳过states查询。
        for i in (1, 2):
            body = json.loads(route.calls[i].request.content)
            assert "issueUpdate" in body["query"]


@pytest.mark.asyncio
async def test_transition_status_unmapped_status_raises_remote_error() -> None:
    """覆盖映射以删除 WONT_FIX，使过渡明确地抛出异常。"""
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(
            client=client,
            config={
                "team_id": "team-uuid-1",
                "status_map": {
                    "OPEN": "Backlog",
                    "IN_PROGRESS": "In Progress",
                    "RESOLVED": "Done",
                    "CLOSED": "Done",
                    # WONT_FIX 故意省略，因此合并不会替换任何内容——但默认状态仍然包含它。
                    # 通过请求一个外部名称在团队工作流中不存在的状态来使用一个不可映射的目标。
                    # 使用一个不可映射的目标：请求一个在团队工作流中不存在外部名称的状态。
                },
            },
        )
        # adapter._status_map 将 WONT_FIX 映射为 "Canceled"。模拟一个不包含 Canceled 状态的工作流，使得 resolve 步骤抛出异常。
        states_response = httpx.Response(
            200,
            json={
                "data": {
                    "workflowStates": {
                        "nodes": [
                            {"id": "state-backlog", "name": "Backlog"},
                            {"id": "state-done", "name": "Done"},
                        ]
                    }
                }
            },
        )
        with respx.mock(assert_all_called=True) as router:
            router.post(LINEAR_GRAPHQL_URL).mock(side_effect=[states_response])
            with pytest.raises(AdapterRemoteError, match="workflow state named 'Canceled'"):
                await adapter.transition_status("issue-1", DefectStatus.WONT_FIX)


# ---------------------------------------------------------------------------
# 将外部状态映射到缺陷状态
# ---------------------------------------------------------------------------


def test_map_external_status_default_map() -> None:
    integration = _make_integration()
    # 默认映射：CLOSED 反向丢失为 RESOLVED，因为两者都正向映射为 "Done" — 反向方向仅存储一个 DefectStatus 每个外部名称（构造时间插入的最后一个生效）。对于 Linear，CLOSED 是因为字典迭代遵循插入顺序，CLOSED 在 :data:`DEFAULT_STATUS_MAP` 中注册在 RESOLVED 之后。
    adapter = LinearAdapter(
        integration=integration,
        http_client=MagicMock(spec=httpx.AsyncClient),
    )
    # 反向别名（Triage → OPEN）在初始化时硬编码。
    # 未知返回 None — 无异常。
    # 正向和反向方向都覆盖默认值。
    # 正向方向：正向映射 RESOLVED → 外部名称是覆盖值。
    # 注册在 :data:`DEFAULT_STATUS_MAP` 之后。
    assert adapter.map_external_status_to_defect_status("Done") is DefectStatus.CLOSED
    assert adapter.map_external_status_to_defect_status("In Progress") is DefectStatus.IN_PROGRESS
    assert adapter.map_external_status_to_defect_status("Backlog") is DefectStatus.OPEN
    assert adapter.map_external_status_to_defect_status("Canceled") is DefectStatus.WONT_FIX
    # 在初始化时连接反向别名（Triage → OPEN）。
    assert adapter.map_external_status_to_defect_status("Triage") is DefectStatus.OPEN
    # 未知返回 None — 无异常。
    assert adapter.map_external_status_to_defect_status("Whatever") is None


def test_status_map_override_from_integration_config() -> None:
    integration = _make_integration(
        config={
            "team_id": "team-1",
            "status_map": {"OPEN": "Triage", "RESOLVED": "Shipped"},
        },
    )
    adapter = LinearAdapter(
        integration=integration,
        http_client=MagicMock(spec=httpx.AsyncClient),
    )
    # 覆盖项在正向与反向两个方向都会体现。
    assert adapter.map_external_status_to_defect_status("Shipped") is DefectStatus.RESOLVED
    # 正向方向：规范的 RESOLVED → 外部名称是覆盖项。
    sm = adapter._status_map
    assert sm.defect_to_external(DefectStatus.RESOLVED) == "Shipped"
    assert sm.defect_to_external(DefectStatus.OPEN) == "Triage"
    # 未被覆盖的键保持默认值。
    assert sm.defect_to_external(DefectStatus.WONT_FIX) == "Canceled"


# ---------------------------------------------------------------------------
# 严重性 ↔ 优先级
# ---------------------------------------------------------------------------


def test_severity_to_priority_table() -> None:
    assert SEVERITY_TO_PRIORITY[Severity.CRITICAL] == 1
    assert SEVERITY_TO_PRIORITY[Severity.HIGH] == 2
    assert SEVERITY_TO_PRIORITY[Severity.MEDIUM] == 3
    assert SEVERITY_TO_PRIORITY[Severity.LOW] == 4


# ---------------------------------------------------------------------------
# 超时/速率限制翻译
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_timeout_translates_to_adapter_timeout_error() -> None:
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        with respx.mock(assert_all_called=True) as router:
            router.post(LINEAR_GRAPHQL_URL).mock(side_effect=httpx.ConnectTimeout("timed out"))
            with pytest.raises(AdapterTimeoutError):
                await adapter.create_external_issue(
                    ExternalIssueInput(
                        defect_id="d",
                        title="t",
                        description="",
                        severity=Severity.LOW,
                    )
                )


@pytest.mark.asyncio
async def test_429_translates_to_rate_limit_error_on_mutation() -> None:
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        with respx.mock(assert_all_called=True) as router:
            router.post(LINEAR_GRAPHQL_URL).mock(
                return_value=httpx.Response(429, json={"error": "throttled"})
            )
            with pytest.raises(AdapterRateLimitError):
                await adapter.create_external_issue(
                    ExternalIssueInput(
                        defect_id="d",
                        title="t",
                        description="",
                        severity=Severity.LOW,
                    )
                )


# ---------------------------------------------------------------------------
# team_id 配置要求
# ---------------------------------------------------------------------------


def test_constructor_raises_when_team_id_missing() -> None:
    integration = _make_integration(config={})
    with pytest.raises(AdapterRemoteError, match="team_id"):
        LinearAdapter(
            integration=integration,
            http_client=MagicMock(spec=httpx.AsyncClient),
        )


# ---------------------------------------------------------------------------
# 协议契约
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_adapter_satisfies_issue_tracker_protocol() -> None:
    """LinearAdapter 满足 @runtime_checkable 协议。"""
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        assert isinstance(adapter, IssueTrackerAdapter)
        assert adapter.kind is IntegrationKind.LINEAR


@pytest.mark.asyncio
async def test_full_contract_suite_passes_with_mocked_transport() -> None:
    """使用 respx-mocked Linear 响应运行 :func:`run_adapter_contract`。

    合同按顺序调用每个协议方法；我们构建了一个小型响应表，使得每个方法返回合理的负载。一种方法中的线形变化将在这里作为合同断言失败显现。
    """
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client)
        with respx.mock(assert_all_called=False) as router:
            issue_payload = {
                "id": "issue-uuid-1",
                "identifier": "ENG-1",
                "url": "https://linear.app/team/issue/ENG-1",
                "title": "contract-test defect title",
                "state": {"id": "state-progress", "name": "In Progress"},
            }

            def _responder(request: httpx.Request) -> httpx.Response:
                body = json.loads(request.content)
                query = body.get("query", "")
                if "viewer" in query:
                    return httpx.Response(
                        200,
                        json={
                            "data": {"viewer": {"id": "u-1", "name": "Bot", "email": "b@x.test"}}
                        },
                    )
                if "issueCreate" in query:
                    return httpx.Response(
                        200,
                        json={"data": {"issueCreate": {"success": True, "issue": issue_payload}}},
                    )
                if "workflowStates" in query:
                    return httpx.Response(
                        200,
                        json={
                            "data": {
                                "workflowStates": {
                                    "nodes": [
                                        {"id": "state-progress", "name": "In Progress"},
                                        {"id": "state-done", "name": "Done"},
                                        {"id": "state-canceled", "name": "Canceled"},
                                        {"id": "state-backlog", "name": "Backlog"},
                                    ]
                                }
                            }
                        },
                    )
                if "issueUpdate" in query:
                    return httpx.Response(
                        200,
                        json={"data": {"issueUpdate": {"success": True, "issue": issue_payload}}},
                    )
                if "IssueFetch" in query or (
                    "issue(" in query and "issueCreate" not in query and "issueUpdate" not in query
                ):
                    return httpx.Response(
                        200,
                        json={"data": {"issue": issue_payload}},
                    )
                return httpx.Response(500, json={"errors": [{"message": "unhandled"}]})

            router.post(LINEAR_GRAPHQL_URL).mock(side_effect=_responder)
            await run_adapter_contract(adapter)


# ---------------------------------------------------------------------------
# 默认地图形状合理性检查
# ---------------------------------------------------------------------------


def test_default_status_map_contents() -> None:
    assert DEFAULT_STATUS_MAP[DefectStatus.OPEN] == "Backlog"
    assert DEFAULT_STATUS_MAP[DefectStatus.IN_PROGRESS] == "In Progress"
    assert DEFAULT_STATUS_MAP[DefectStatus.RESOLVED] == "Done"
    assert DEFAULT_STATUS_MAP[DefectStatus.CLOSED] == "Done"
    assert DEFAULT_STATUS_MAP[DefectStatus.WONT_FIX] == "Canceled"


# ---------------------------------------------------------------------------
# 生命周期工厂注册
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lifespan_registers_linear_adapter_factory() -> None:
    """``app.state.adapter_factories[LINEAR]`` 是可调用的，并生成一个 LinearAdapter。"""
    app = create_app()
    async with LifespanManager(app):
        factories = getattr(app.state, "adapter_factories", None)
        assert factories is not None
        factory = factories.get(IntegrationKind.LINEAR)
        assert callable(factory)
        async with httpx.AsyncClient() as client:
            integration = _make_integration()
            adapter = factory(integration=integration, http_client=client)
            assert isinstance(adapter, LinearAdapter)
            assert isinstance(adapter, IssueTrackerAdapter)


# ---------------------------------------------------------------------------
# Stub 加密端到端测试
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_custom_crypto_service_is_invoked_for_token_resolution() -> None:
    crypto = _StubCrypto({"LINEAR_API_KEY": "stub-token"})
    async with httpx.AsyncClient() as client:
        adapter = _build_adapter(client=client, crypto=crypto)
        with respx.mock(assert_all_called=True) as router:
            route = router.post(LINEAR_GRAPHQL_URL).mock(
                return_value=httpx.Response(200, json={"data": {"viewer": {"id": "u"}}})
            )
            await adapter.test_connection()
        assert route.calls.last.request.headers["authorization"] == "stub-token"
