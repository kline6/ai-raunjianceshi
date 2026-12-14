"""测试 :class:`AdapterRegistry` + 协议契约框架 (M1d-11)。

覆盖范围：

* 注册 CRUD — 注册 / 获取 / 列表 / 重复注册（警告并替换）。
* :class:`AdapterNotRegistered` 在缺少类型时抛出，可捕获为 :class:`KeyError`。
* 合约测试在注册零个适配器时通过（M1d-11 要求："合约测试在零个适配器时通过"）。
* 模拟适配器实现协议通过完整合约。
* :class:`AdapterAuthError`（及其兄弟类）可捕获为 :class:`AdapterError`。
* :class:`StatusMap` 双向且大小写不敏感查找。
* DTO 反向传输 — :class:`ExternalIssue` / :class:`ExternalIssueInput` /
:class:`ConnectionTestResult` `model_dump` → `model_validate` 保持不变。
* Lifespan 为 ``app.state.adapter_registry`` + :func:`get_adapter_registry`
Depends 辅助函数返回它。

模拟适配器在此模块中（不位于 ``conftest.py`` 下），以保持契约界面为单个文件，便于代码审查。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from asgi_lifespan import LifespanManager
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from integrations_contract import run_adapter_contract
from divine_api.deps.integrations import get_adapter_registry
from divine_api.integrations import adapter_registry as singleton_registry
from divine_api.integrations import registry as registry_module
from divine_api.integrations.base import (
    AdapterAuthError,
    AdapterError,
    AdapterRateLimitError,
    AdapterRemoteError,
    AdapterTimeoutError,
    ConnectionTestResult,
    ExternalIssue,
    ExternalIssueInput,
    IssueTrackerAdapter,
    StatusMap,
)
from divine_api.integrations.registry import AdapterNotRegistered, AdapterRegistry
from divine_api.main import create_app
from divine_shared.domain.enums import DefectStatus, IntegrationKind, Severity

# ---------------------------------------------------------------------------
# 模拟适配器 — 通过内存中的记录实现协议表面。
# ---------------------------------------------------------------------------


class _MockAdapter:
    """用于注册/合约测试的确定性适配器。

    每次调用都会被记录，以便断言可以验证协议合约，而无需真实的HTTP/MCP传输。`kind`默认为：`IntegrationKind.JIRA`，因为Jira是第一个落地的具体适配器（PR-12）。
    """

    def __init__(self, kind: IntegrationKind = IntegrationKind.JIRA) -> None:
        self.kind = kind
        self._issues: dict[str, ExternalIssue] = {}
        self._next_id = 1
        self.transitions: list[tuple[str, DefectStatus]] = []
        self._status_map = StatusMap(
            {
                DefectStatus.OPEN: "Open",
                DefectStatus.IN_PROGRESS: "In Progress",
                DefectStatus.RESOLVED: "Resolved",
                DefectStatus.CLOSED: "Closed",
                DefectStatus.WONT_FIX: "Won't Do",
            }
        )

    async def test_connection(self) -> ConnectionTestResult:
        return ConnectionTestResult(ok=True, account_id="mock-acct", display_name="Mock Bot")

    async def create_external_issue(self, body: ExternalIssueInput) -> ExternalIssue:
        key = f"MOCK-{self._next_id}"
        self._next_id += 1
        issue = ExternalIssue(
            external_id=key,
            external_key=key,
            external_url=f"https://mock.example/{key}",
            external_status="Open",
            raw_payload={"title": body.title, "labels": list(body.labels)},
        )
        self._issues[key] = issue
        return issue

    async def update_external_issue(
        self, external_key: str, body: ExternalIssueInput
    ) -> ExternalIssue:
        previous = self._issues.get(external_key)
        status = previous.external_status if previous is not None else "Open"
        updated = ExternalIssue(
            external_id=external_key,
            external_key=external_key,
            external_url=f"https://mock.example/{external_key}",
            external_status=status,
            raw_payload={"title": body.title, "labels": list(body.labels)},
        )
        self._issues[external_key] = updated
        return updated

    async def fetch_external_issue(self, external_key: str) -> ExternalIssue:
        existing = self._issues.get(external_key)
        if existing is not None:
            return existing
        # 为未知键合成一个占位符，以便合约测试的“根据外部键创建后获取”路径可以不受适配器内存缓存的影响。
        # 由 external_key 推导而来并在 create" path 中生效，无论
        # 注册表 CRUD
        return ExternalIssue(
            external_id=external_key,
            external_key=external_key,
            external_url=f"https://mock.example/{external_key}",
            external_status="Open",
        )

    async def transition_status(self, external_key: str, new_status: DefectStatus) -> None:
        self.transitions.append((external_key, new_status))
        ext_name = self._status_map.defect_to_external(new_status)
        if ext_name is not None and external_key in self._issues:
            prior = self._issues[external_key]
            self._issues[external_key] = prior.model_copy(update={"external_status": ext_name})

    def map_external_status_to_defect_status(self, external_status: str) -> DefectStatus | None:
        return self._status_map.external_to_defect(external_status)


# ---------------------------------------------------------------------------
# 修改快照不应影响注册表。
# ---------------------------------------------------------------------------


def test_registry_register_and_get_round_trip() -> None:
    registry = AdapterRegistry()
    adapter = _MockAdapter(IntegrationKind.JIRA)

    registry.register(adapter)

    assert registry.get(IntegrationKind.JIRA) is adapter
    assert IntegrationKind.JIRA in registry
    assert len(registry) == 1


def test_registry_list_kinds_returns_snapshot() -> None:
    registry = AdapterRegistry()
    registry.register(_MockAdapter(IntegrationKind.JIRA))
    registry.register(_MockAdapter(IntegrationKind.LINEAR))

    kinds = registry.list_kinds()

    assert set(kinds) == {IntegrationKind.JIRA, IntegrationKind.LINEAR}
    # 修改快照不得影响注册表。
    kinds.clear()
    assert len(registry) == 2


def test_registry_get_unknown_kind_raises_adapter_not_registered() -> None:
    registry = AdapterRegistry()

    with pytest.raises(AdapterNotRegistered) as exc_info:
        registry.get(IntegrationKind.GITHUB)

    # KeyError 父类被保留，因此遗留的 `except KeyError` 仍然可以捕获异常。
    assert isinstance(exc_info.value, KeyError)
    assert IntegrationKind.GITHUB.value in str(exc_info.value)


def test_registry_duplicate_register_replaces_and_warns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = AdapterRegistry()
    first = _MockAdapter(IntegrationKind.JIRA)
    second = _MockAdapter(IntegrationKind.JIRA)
    warnings: list[tuple[str, dict[str, object]]] = []

    def _capture_warning(message: str, *args: object, **kwargs: object) -> None:
        extra = kwargs.get("extra", {})
        extra_dict = dict(extra) if isinstance(extra, Mapping) else {}
        warnings.append((message, extra_dict))

    monkeypatch.setattr(registry_module.logger, "warning", _capture_warning)

    registry.register(first)
    registry.register(second)

    assert registry.get(IntegrationKind.JIRA) is second
    assert warnings == [
        (
            "adapter_registry.replace",
            {
                "kind": IntegrationKind.JIRA.value,
                "existing": "_MockAdapter",
                "new": "_MockAdapter",
            },
        )
    ]


# ---------------------------------------------------------------------------
# 合同架构
# ---------------------------------------------------------------------------


def test_contract_zero_adapters_lists_empty() -> None:
    """M1d-11 防御性编程：合约测试在没有任何适配器注册的情况下运行干净。

    模块级别的单例在新进程中为空。我们验证不变量，而不是重新运行参数化的合约类（pytest会从contract.py中自动收集这些类）。
    """
    registry = AdapterRegistry()
    assert registry.list_kinds() == []
    assert len(registry) == 0


@pytest.mark.asyncio
async def test_contract_passes_for_mock_adapter() -> None:
    """满足协议的模拟适配器通过所有合约断言。"""
    adapter = _MockAdapter()
    # 使用 `isinstance` 检查 @runtime_checkable 协议。
    assert isinstance(adapter, IssueTrackerAdapter)
    await run_adapter_contract(adapter)


# ---------------------------------------------------------------------------
# 错误
# ---------------------------------------------------------------------------


def test_adapter_auth_error_catchable_as_adapter_error() -> None:
    """所有AdapterError的子类都必须可以通过基类捕获。"""
    for cls in (AdapterAuthError, AdapterRateLimitError, AdapterTimeoutError, AdapterRemoteError):
        try:
            raise cls("boom")
        except AdapterError as exc:
            assert isinstance(exc, cls)
        else:  # pragma: no cover — 如果 AdapterError 不是父类则大声失败
            pytest.fail(f"{cls.__name__} did not subclass AdapterError")


# ---------------------------------------------------------------------------
# StatusMap
# ---------------------------------------------------------------------------


def test_status_map_bidirectional_lookup() -> None:
    sm = StatusMap(
        {
            DefectStatus.OPEN: "Open",
            DefectStatus.IN_PROGRESS: "In Progress",
            DefectStatus.RESOLVED: "Resolved",
        }
    )

    assert sm.defect_to_external(DefectStatus.IN_PROGRESS) == "In Progress"
    # 对外部部分不区分大小写。
    assert sm.external_to_defect("in progress") is DefectStatus.IN_PROGRESS
    assert sm.external_to_defect("IN PROGRESS") is DefectStatus.IN_PROGRESS
    # 未知外部状态返回 None 而不是抛出异常。
    assert sm.external_to_defect("nonexistent") is None
    # 未映射的 DefectStatus 在正向方向也返回 None。
    assert sm.defect_to_external(DefectStatus.WONT_FIX) is None


def test_status_map_register_alias_widens_reverse_direction() -> None:
    sm = StatusMap({DefectStatus.OPEN: "Open"})
    # “待办事项”也应该映射为 OPEN 而不覆盖标准的“Open”。
    sm.register_alias("To Do", DefectStatus.OPEN)

    assert sm.external_to_defect("to do") is DefectStatus.OPEN
    # 标准正向方向未改变。
    assert sm.defect_to_external(DefectStatus.OPEN) == "Open"


# ---------------------------------------------------------------------------
# DTO 循环测试
# ---------------------------------------------------------------------------


def test_external_issue_pydantic_round_trip() -> None:
    issue = ExternalIssue(
        external_id="abc-123",
        external_key="PROJ-1",
        external_url="https://example/PROJ-1",
        external_status="In Progress",
        raw_payload={"foo": "bar"},
    )

    payload = issue.model_dump()
    rehydrated = ExternalIssue.model_validate(payload)

    assert rehydrated == issue
    assert rehydrated.raw_payload == {"foo": "bar"}


def test_external_issue_input_pydantic_round_trip() -> None:
    body = ExternalIssueInput(
        defect_id="defc_1",
        title="defect title",
        description="long description",
        severity=Severity.CRITICAL,
        labels=["bug", "auto"],
        assignee_external_id="user-1",
        run_id="run_1",
        test_case_public_id="TC-1",
    )

    payload = body.model_dump()
    rehydrated = ExternalIssueInput.model_validate(payload)

    assert rehydrated == body


def test_connection_test_result_defaults_to_none_metadata() -> None:
    failure = ConnectionTestResult(ok=False, error="auth failed")
    assert failure.account_id is None and failure.display_name is None
    success = ConnectionTestResult(ok=True, account_id="u1", display_name="Bot")
    assert success.error is None


# ---------------------------------------------------------------------------
# 生命周期绑定 + Depends 辅助函数
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lifespan_wires_app_state_adapter_registry() -> None:
    app = create_app()
    async with LifespanManager(app):
        registry = app.state.adapter_registry
        assert isinstance(registry, AdapterRegistry)
        # Lifespan 必须返回进程单例 — 而不是每个应用的副本 —
        # 因此 PR-12..15 的导入时注册会落地到请求可以访问的地方。
        assert registry is singleton_registry


@pytest.mark.asyncio
async def test_get_adapter_registry_dependency_returns_app_state_instance() -> None:
    app = FastAPI()
    test_registry = AdapterRegistry()
    test_registry.register(_MockAdapter(IntegrationKind.JIRA))
    app.state.adapter_registry = test_registry

    # FastAPI 的 ``Depends(...)`` 在参数默认值中的用法是经典的依赖注入
    # idiom (参见每个文件的 ``pyproject.toml`` 中的 per-file-ignores 用于 routers/deps); tests
    # 很少使用它，因此这里的弃用检查是局部的。
    @app.get("/__kinds")
    async def list_kinds(
        registry: AdapterRegistry = Depends(get_adapter_registry),  # noqa: B008
    ) -> dict[str, Any]:
        return {"kinds": [k.value for k in registry.list_kinds()]}

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/__kinds")
    assert response.status_code == 200
    assert response.json() == {"kinds": [IntegrationKind.JIRA.value]}
