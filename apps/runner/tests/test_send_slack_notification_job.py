"""``send_slack_notification`` ARQ 任务的测试（M1d-15）。

覆盖范围：

* 正常路径：webhook 返回 200 → ``{"sent": True}``。
* attempt < max_tries 时的瞬时适配器失败 → 重新抛出让 ARQ 重试。
* 终态失败（attempt == max_tries）：把 ``integration.status=error`` 翻转，
  在 ``workspace:<wsId>`` Redis 频道上发出 ``integration.error``，返回
  ``{"sent": False, "error": ...}``（调用方吞掉，worker 才不会死循环）。
* integration / defect 行缺失时任务提前退出。

该任务唯一的外部协作者是它从 :data:`notifier_factories` 解析的适配器
工厂；我们每个测试注册一个假工厂，好让测试保持轻快，
也不必搭真实的 httpx + Slack mock。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from divine_api.integrations.base import (
    AdapterError,
    AdapterRemoteError,
    AdapterTimeoutError,
    DefectEvent,
    NotificationResult,
    NotifierAdapter,
)
from divine_api.integrations.registry import NotifierFactory, notifier_factories
from divine_db.models.defect import Defect
from divine_db.models.integration import Integration
from divine_runner.jobs.send_slack_notification import (
    JOB_MAX_TRIES,
    send_slack_notification,
)
from divine_shared.domain.enums import DefectStatus, DiagnosisKind, IntegrationKind, Severity

# ---------------------------------------------------------------------------
# 假实现
# ---------------------------------------------------------------------------


def _make_integration() -> Integration:
    integration = Integration(
        id="int_slack_1",
        workspace_id="ws_1",
        kind=IntegrationKind.SLACK,
        name="Slack",
        config={"divine_base_url": "https://app.example"},
        secrets_encrypted=json.dumps({"webhook_url": "https://hooks.slack.com/services/T/B/X"}),
        status="active",
    )
    return integration


def _make_defect() -> Defect:
    defect = Defect(
        id="defc_1",
        public_id="DEF-1",
        workspace_id="ws_1",
        title="Failing login",
        severity=Severity.HIGH,
        status=DefectStatus.OPEN,
        run_id="run_1",
        agent_diagnosis_kind=DiagnosisKind.REGRESSION,
        created_by="user-1",
    )
    return defect


class _FakeSession:
    """内存 session 桩件，满足任务所需的那点 session 接口。"""

    def __init__(self, integration: Integration | None, defect: Defect | None) -> None:
        self._integration = integration
        self._defect = defect
        self.added: list[object] = []
        self.committed = False

    async def get(self, model: type, id_: str) -> object | None:
        if model is Defect:
            return self._defect
        if model is Integration:
            return self._integration
        return None

    def add(self, instance: object) -> None:
        self.added.append(instance)

    async def commit(self) -> None:
        self.committed = True

    async def flush(self) -> None:
        return None


def _session_factory(
    integration: Integration | None,
    defect: Defect | None,
) -> Callable[[], Any]:
    """仿 ``async_sessionmaker`` —— 一个返回异步 ctx session 的可调用对象。"""

    @asynccontextmanager
    async def factory() -> AsyncIterator[_FakeSession]:
        yield _FakeSession(integration, defect)

    return factory


@dataclass
class _RecordingRedis:
    published: dict[str, list[str]] = field(default_factory=dict)

    async def publish(self, channel: str, message: str) -> int:
        self.published.setdefault(channel, []).append(message)
        return 1


class _FakeAdapter:
    """由一串 outcomes 驱动的确定性 NotifierAdapter 替身。"""

    kind = IntegrationKind.SLACK

    def __init__(
        self,
        *,
        outcomes: list[str | type[Exception]],
    ) -> None:
        self._outcomes = outcomes
        self._i = 0
        self.calls: list[DefectEvent] = []

    async def test_connection(self) -> Any:  # pragma: no cover — unused in this suite
        raise NotImplementedError

    async def send_notification(
        self,
        event: DefectEvent,
        config: dict[str, Any],
        secrets: dict[str, Any],
    ) -> NotificationResult:
        self.calls.append(event)
        idx = min(self._i, len(self._outcomes) - 1)
        outcome = self._outcomes[idx]
        self._i += 1
        if isinstance(outcome, type) and issubclass(outcome, Exception):
            raise outcome("synthetic")
        if outcome == "OK":
            return NotificationResult(sent=True)
        if outcome == "RETURN_FAILED":
            return NotificationResult(sent=False, error="adapter returned False")
        raise AssertionError(f"unknown outcome {outcome!r}")


# 在类型检查期确认 Protocol 归属，避免测试桩件
# 悄悄偏离适配器契约。
def _confirm_fake_adapter_is_protocol() -> None:
    fake: NotifierAdapter = _FakeAdapter(outcomes=["OK"])
    assert fake.kind is IntegrationKind.SLACK


@pytest.fixture()
def _isolate_registry() -> Iterator[dict[IntegrationKind, NotifierFactory]]:
    """每个测试都替换模块级注册表的内容。

    任务从模块级 dict 解析工厂；测试按用例注册假工厂。
    拆除时重置该 dict，免得后面的测试继承到过期的
    工厂。
    """
    original = dict(notifier_factories)
    notifier_factories.clear()
    yield notifier_factories
    notifier_factories.clear()
    notifier_factories.update(original)


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_happy_path_returns_sent_true(
    _isolate_registry: dict[IntegrationKind, NotifierFactory],
) -> None:
    integration = _make_integration()
    defect = _make_defect()
    adapter = _FakeAdapter(outcomes=["OK"])
    _isolate_registry[IntegrationKind.SLACK] = lambda _i, _h: adapter

    ctx = {
        "session_factory": _session_factory(integration, defect),
        "redis": _RecordingRedis(),
        "job_try": 1,
    }
    result = await send_slack_notification(ctx, "int_slack_1", "defc_1")
    assert result == {"sent": True}
    # 适配器收到了投影后的 DefectEvent。
    assert len(adapter.calls) == 1
    assert adapter.calls[0].defect_public_id == "DEF-1"
    assert adapter.calls[0].severity is Severity.HIGH


# ---------------------------------------------------------------------------
# 行缺失
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_missing_integration_returns_not_found(
    _isolate_registry: dict[IntegrationKind, NotifierFactory],
) -> None:
    _isolate_registry[IntegrationKind.SLACK] = lambda _i, _h: _FakeAdapter(outcomes=["OK"])
    ctx = {
        "session_factory": _session_factory(None, _make_defect()),
        "redis": _RecordingRedis(),
        "job_try": 1,
    }
    result = await send_slack_notification(ctx, "int_missing", "defc_1")
    assert result == {"sent": False, "error": "INTEGRATION_NOT_FOUND"}


@pytest.mark.asyncio
async def test_missing_defect_returns_not_found(
    _isolate_registry: dict[IntegrationKind, NotifierFactory],
) -> None:
    _isolate_registry[IntegrationKind.SLACK] = lambda _i, _h: _FakeAdapter(outcomes=["OK"])
    ctx = {
        "session_factory": _session_factory(_make_integration(), None),
        "redis": _RecordingRedis(),
        "job_try": 1,
    }
    result = await send_slack_notification(ctx, "int_slack_1", "missing")
    assert result == {"sent": False, "error": "DEFECT_NOT_FOUND"}


@pytest.mark.asyncio
async def test_wrong_kind_returns_mismatch(
    _isolate_registry: dict[IntegrationKind, NotifierFactory],
) -> None:
    integration = _make_integration()
    integration.kind = IntegrationKind.JIRA
    _isolate_registry[IntegrationKind.SLACK] = lambda _i, _h: _FakeAdapter(outcomes=["OK"])
    ctx = {
        "session_factory": _session_factory(integration, _make_defect()),
        "redis": _RecordingRedis(),
        "job_try": 1,
    }
    result = await send_slack_notification(ctx, "int_slack_1", "defc_1")
    assert result == {"sent": False, "error": "INTEGRATION_KIND_MISMATCH"}


# ---------------------------------------------------------------------------
# 瞬时失败时的重试（attempt < max_tries → 重抛让 ARQ 重试）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_transient_remote_error_reraises_for_arq_retry(
    _isolate_registry: dict[IntegrationKind, NotifierFactory],
) -> None:
    integration = _make_integration()
    defect = _make_defect()
    _isolate_registry[IntegrationKind.SLACK] = lambda _i, _h: _FakeAdapter(
        outcomes=[AdapterRemoteError]
    )
    ctx = {
        "session_factory": _session_factory(integration, defect),
        "redis": _RecordingRedis(),
        "job_try": 1,  # 第一次尝试 —— ARQ 应拿到异常
    }
    with pytest.raises(AdapterRemoteError):
        await send_slack_notification(ctx, "int_slack_1", "defc_1")
    # 瞬时失败时状态不动（只在终态才翻转）。
    assert integration.status == "active"


@pytest.mark.asyncio
async def test_transient_timeout_reraises_for_arq_retry(
    _isolate_registry: dict[IntegrationKind, NotifierFactory],
) -> None:
    _isolate_registry[IntegrationKind.SLACK] = lambda _i, _h: _FakeAdapter(
        outcomes=[AdapterTimeoutError]
    )
    integration = _make_integration()
    defect = _make_defect()
    ctx = {
        "session_factory": _session_factory(integration, defect),
        "redis": _RecordingRedis(),
        "job_try": 3,  # 飞行中的重试
    }
    with pytest.raises(AdapterTimeoutError):
        await send_slack_notification(ctx, "int_slack_1", "defc_1")


@pytest.mark.asyncio
async def test_adapter_returned_failed_reraises_until_terminal(
    _isolate_registry: dict[IntegrationKind, NotifierFactory],
) -> None:
    """适配器返回 ``sent=False``（不抛异常）→ 视作瞬时失败，重新抛出。"""
    _isolate_registry[IntegrationKind.SLACK] = lambda _i, _h: _FakeAdapter(
        outcomes=["RETURN_FAILED"]
    )
    integration = _make_integration()
    defect = _make_defect()
    ctx = {
        "session_factory": _session_factory(integration, defect),
        "redis": _RecordingRedis(),
        "job_try": 1,
    }
    with pytest.raises(AdapterError):
        await send_slack_notification(ctx, "int_slack_1", "defc_1")


# ---------------------------------------------------------------------------
# 终态失败（attempt == max_tries → 返回 + 副作用）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_terminal_failure_marks_integration_error_and_broadcasts(
    _isolate_registry: dict[IntegrationKind, NotifierFactory],
) -> None:
    integration = _make_integration()
    defect = _make_defect()
    _isolate_registry[IntegrationKind.SLACK] = lambda _i, _h: _FakeAdapter(
        outcomes=[AdapterRemoteError]
    )
    redis = _RecordingRedis()
    ctx = {
        "session_factory": _session_factory(integration, defect),
        "redis": redis,
        "job_try": JOB_MAX_TRIES,  # 最后一次许可的尝试 —— 终态
    }
    result = await send_slack_notification(ctx, "int_slack_1", "defc_1")

    assert result["sent"] is False
    assert isinstance(result["error"], str) and "synthetic" in result["error"]
    # integration 行被翻成 ``error``。
    assert integration.status == "error"
    # WS 广播打到了 workspace:<wsId> 频道。
    messages = redis.published.get("workspace:ws_1", [])
    assert len(messages) == 1
    payload = json.loads(messages[0])
    assert payload["event"] == "integration.error"
    assert payload["data"]["integrationId"] == "int_slack_1"
    assert payload["data"]["kind"] == "SLACK"
    assert payload["data"]["defectId"] == "defc_1"


@pytest.mark.asyncio
async def test_terminal_failure_for_adapter_returned_failed_marks_error(
    _isolate_registry: dict[IntegrationKind, NotifierFactory],
) -> None:
    """适配器在最后一次尝试返回 ``sent=False`` → 进入终态处理。"""
    integration = _make_integration()
    defect = _make_defect()
    _isolate_registry[IntegrationKind.SLACK] = lambda _i, _h: _FakeAdapter(
        outcomes=["RETURN_FAILED"]
    )
    redis = _RecordingRedis()
    ctx = {
        "session_factory": _session_factory(integration, defect),
        "redis": redis,
        "job_try": JOB_MAX_TRIES,
    }
    result = await send_slack_notification(ctx, "int_slack_1", "defc_1")
    assert result["sent"] is False
    assert integration.status == "error"
    assert "workspace:ws_1" in redis.published
