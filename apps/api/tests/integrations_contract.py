"""适用于 :class:`IssueTrackerAdapter` 实现的可复用合约测试。

PR-12..15 各自注册一个具体的适配器；下方的合约测试运行 ``pytest.mark.parametrize``，
覆盖当前在 :data:`adapter_registry` 中的每一个适配器，并断言协议表面上的基础 CRUD 往返可用。

在**没有适配器注册**的情况下（M1d-11 基线），参数化元组为空，pytest 报告测试已收集但跳过、
没有失败，满足 M1d-11 的验收标准“合约测试在没有适配器的情况下通过”。

适配器在 PR-12..15 中各自拥有自己的适配器测试 —— 本模块是每个适配器都必须通过的**共享**合约，
与传输格式无关。

从测试模块这样使用::

    from integrations_contract import IssueTrackerAdapterContract


    class TestJiraAdapter(IssueTrackerAdapterContract):
        pass  # 自动参数化注册表

或者直接调用 :func:`run_adapter_contract`，传入预构建的适配器，用于测试需要注入模拟传输的场景。
"""

from __future__ import annotations

from typing import Any

import pytest
from divine_api.integrations.base import (
    ConnectionTestResult,
    ExternalIssue,
    ExternalIssueInput,
    IssueTrackerAdapter,
)
from divine_api.integrations.registry import adapter_registry
from divine_shared.domain.enums import DefectStatus, Severity


def _sample_input(defect_id: str = "defc_test_0001") -> ExternalIssueInput:
    """稳定的样本载荷在合约断言中重复使用。"""
    return ExternalIssueInput(
        defect_id=defect_id,
        title="contract-test defect title",
        description="contract-test defect description",
        severity=Severity.HIGH,
        labels=["contract", "auto-test"],
        assignee_external_id=None,
        run_id="run_test_0001",
        test_case_public_id="TC-0001",
    )


async def _assert_protocol_methods(adapter: IssueTrackerAdapter) -> None:
    """基础：``@runtime_checkable``协议成员资格+``kind``属性。"""
    assert isinstance(adapter, IssueTrackerAdapter), (
        f"{type(adapter).__name__} does not satisfy IssueTrackerAdapter Protocol"
    )
    # ``kind``是协议表面的一部分——IntegrationKind枚举值。
    assert adapter.kind is not None, "adapter.kind must be set to an IntegrationKind"


async def _assert_test_connection(adapter: IssueTrackerAdapter) -> None:
    """``test_connection`` 返回一个类型为 :class:`ConnectionTestResult` 的结果。"""
    result = await adapter.test_connection()
    assert isinstance(result, ConnectionTestResult)


async def _assert_create_issue(adapter: IssueTrackerAdapter) -> ExternalIssue:
    """``create_external_issue`` 返回一个非空的 :class:`ExternalIssue`。"""
    issue = await adapter.create_external_issue(_sample_input())
    assert isinstance(issue, ExternalIssue)
    assert issue.external_id, "ExternalIssue.external_id must be non-empty"
    assert issue.external_url, "ExternalIssue.external_url must be non-empty"
    return issue


async def _assert_update_round_trip(adapter: IssueTrackerAdapter, key: str) -> None:
    """``update_external_issue`` 接受先前的键并返回刷新后的问题实例。"""
    updated = await adapter.update_external_issue(key, _sample_input())
    assert isinstance(updated, ExternalIssue)
    # ``external_key`` / ``external_id``在相同问题的更新中应保持稳定。
    assert updated.external_key == key or updated.external_id == key


async def _assert_fetch_round_trip(adapter: IssueTrackerAdapter, key: str) -> None:
    """``fetch_external_issue`` 根据 ``key`` 返回一个实时的 :class:`ExternalIssue`。"""
    fetched = await adapter.fetch_external_issue(key)
    assert isinstance(fetched, ExternalIssue)
    assert fetched.external_key == key or fetched.external_id == key


async def _assert_transition(adapter: IssueTrackerAdapter, key: str) -> None:
    """``transition_status`` 对于已知的 :class:`DefectStatus` 不抛出异常。"""
    await adapter.transition_status(key, DefectStatus.IN_PROGRESS)


def _assert_status_map(adapter: IssueTrackerAdapter) -> None:
    """``map_external_status_to_defect_status`` 返回 DefectStatus 或 None — 从不抛出异常。"""
    result = adapter.map_external_status_to_defect_status("unknown-status-xyz")
    assert result is None or isinstance(result, DefectStatus)


async def run_adapter_contract(adapter: IssueTrackerAdapter) -> None:
    """针对一个适配器实例运行完整的合约测试集。

    对于希望注入模拟对象（例如，MCP 会话的 Jira 模拟，``respx`` 播放带 Linear 的）的单个适配器测试很有用。下面的注册表参数化类为每个注册的适配器分派到这里。
    """
    await _assert_protocol_methods(adapter)
    await _assert_test_connection(adapter)
    issue = await _assert_create_issue(adapter)
    await _assert_update_round_trip(adapter, issue.external_key)
    await _assert_fetch_round_trip(adapter, issue.external_key)
    await _assert_transition(adapter, issue.external_key)
    _assert_status_map(adapter)


def _registered_adapters() -> list[Any]:
    """在收集时快照注册表。

    返回具体的适配器（而不是种类），以便 pytest 的 ``ids=`` 可以渲染适配器类名。如果没有注册，它返回 ``[]``，参数化测试不会生成任何测试用例 —— pytest 报告“没有为该 ID 运行测试”而不是失败。
    """
    return [adapter_registry.get(k) for k in adapter_registry.list_kinds()]


class IssueTrackerAdapterContract:
    """可重用的合约测试集，参数化为每个注册的适配器。

    具体的测试模块继承此类以自动为当前在 :data:`adapter_registry` 中的每个适配器运行完整的合约。如果没有适配器注册（M1d-11 基线），pytest 收集该类但报告参数化测试没有迭代次数 —— 这是预期的 M1d-11 要求（“合约测试在没有适配器的情况下通过”）。
    """

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "adapter",
        _registered_adapters(),
        ids=lambda a: type(a).__name__,
    )
    async def test_adapter_satisfies_contract(self, adapter: IssueTrackerAdapter) -> None:
        """单个适配器的端到端协议合约。"""
        await run_adapter_contract(adapter)
