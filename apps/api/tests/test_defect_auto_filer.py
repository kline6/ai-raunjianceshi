""":mod:`divine_api.services.defect_auto_filer` 的测试（M1d-10）。

覆盖矩阵：

* :class:`DefectCategorizer` — 每个 ``_RULES`` 行一个测试 + MANUAL_TRIAGE 作为后备。
* 从 :class:`Priority` 映射到 :class:`Severity` 的严重性。
* :class:`DefectAutoFiler.file_for_failed_step` 的成功路径 — 缺陷行插入，`defect.created` 工作区广播恰好一次，审计行写入，ARQ 任务入队。
* 重复性 — 同一 ``(run, case)`` 的第二次调用返回 ``None``（部分唯一索引获胜）。
* ARQ 入队行为 — 无集成 / Slack 仅 / 两者皆有集成。
* 自动处理程序从不抛出异常到调用者（作为最后的安全网）。

测试为纯单元测试：每个合作者（会话、Redis、ARQ 池、分类器）都是记录器模拟，因此我们不需要为这个测试集使用 Postgres 测试容器。数据库的部分唯一索引通过一个假的 :class:`sqlalchemy.exc.IntegrityError` 间接覆盖；实际索引的集成测试与 ``packages/db`` 目录下的迁移测试一起存在。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import MagicMock

import pytest
from divine_api.services.defect_auto_filer import (
    CategorizedDefect,
    DefectAutoFiler,
    DefectCategorizer,
    severity_for_priority,
)
from divine_db.models.case import TestCase
from divine_db.models.defect import Defect
from divine_db.models.integration import Integration
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run, RunStep
from divine_shared.domain.enums import (
    CaseSource,
    CaseStatus,
    DiagnosisKind,
    IntegrationKind,
    Priority,
    RunStatus,
    RunTrigger,
    Severity,
    StepOutcome,
    TargetKind,
)
from sqlalchemy.exc import IntegrityError

# ---------------------------------------------------------------------------
# DefectCategorizer —— `_RULES` 每行一条测试 + 回退
# ---------------------------------------------------------------------------


@pytest.fixture()
def categorizer() -> DefectCategorizer:
    return DefectCategorizer()


def test_categorizer_regression_keyword_status_changed_returns_REGRESSION(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(
            stderr="",
            stdout="",
            assertion_message="Expected 200 OK but got 500 Internal Server Error",
        )
        is DiagnosisKind.REGRESSION
    )


def test_categorizer_status_code_inequality_returns_REGRESSION(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(
            stderr="status 200 != 404",
            stdout="",
            assertion_message=None,
        )
        is DiagnosisKind.REGRESSION
    )


def test_categorizer_flake_keyword_timeout_returns_FLAKE(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(
            stderr="Timeout exceeded while waiting for selector",
            stdout="",
            assertion_message=None,
        )
        is DiagnosisKind.FLAKE
    )


def test_categorizer_intermittent_returns_FLAKE(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(
            stderr="intermittent network error during retry",
            stdout="",
            assertion_message=None,
        )
        is DiagnosisKind.FLAKE
    )


def test_categorizer_infra_keyword_econnrefused_returns_INFRA(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(
            stderr="ECONNREFUSED 127.0.0.1:5432",
            stdout="",
            assertion_message=None,
        )
        is DiagnosisKind.INFRA
    )


def test_categorizer_503_returns_INFRA(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(
            stderr="",
            stdout="HTTP 503 service unavailable",
            assertion_message=None,
        )
        is DiagnosisKind.INFRA
    )


def test_categorizer_spec_drift_jsonpath_no_match_returns_SPEC_DRIFT(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(
            stderr="",
            stdout="",
            assertion_message="jsonpath $.user.email no match",
        )
        is DiagnosisKind.SPEC_DRIFT
    )


def test_categorizer_schema_mismatch_returns_SPEC_DRIFT(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(
            stderr="schema mismatch on response body",
            stdout="",
            assertion_message=None,
        )
        is DiagnosisKind.SPEC_DRIFT
    )


def test_categorizer_unknown_failure_returns_MANUAL_TRIAGE_fallback(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(
            stderr="Unknown error: panic",
            stdout="",
            assertion_message=None,
        )
        is DiagnosisKind.MANUAL_TRIAGE
    )


def test_categorizer_all_empty_inputs_returns_MANUAL_TRIAGE_fallback(
    categorizer: DefectCategorizer,
) -> None:
    assert (
        categorizer.categorize(stderr="", stdout="", assertion_message=None)
        is DiagnosisKind.MANUAL_TRIAGE
    )


def test_categorizer_infra_wins_over_flake_when_both_match(
    categorizer: DefectCategorizer,
) -> None:
    """`_RULES` 的顺序是关键：INFRA 优先于 FLAKE。"""
    assert (
        categorizer.categorize(
            stderr="ECONNREFUSED then timeout",
            stdout="",
            assertion_message=None,
        )
        is DiagnosisKind.INFRA
    )


# ---------------------------------------------------------------------------
# severity_for_priority —— 完整矩阵
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("priority", "expected"),
    [
        (Priority.P0, Severity.CRITICAL),
        (Priority.P1, Severity.HIGH),
        (Priority.P2, Severity.MEDIUM),
        (Priority.P3, Severity.LOW),
    ],
)
def test_severity_for_priority_maps_each_priority_to_expected_severity(
    priority: Priority, expected: Severity
) -> None:
    assert severity_for_priority(priority) is expected


def test_severity_for_priority_none_defaults_to_medium() -> None:
    assert severity_for_priority(None) is Severity.MEDIUM


# ---------------------------------------------------------------------------
# DefectAutoFiler —— happy path + 副作用
# ---------------------------------------------------------------------------


@dataclass
class _RecordingRedis:
    published: dict[str, list[str]] = field(default_factory=dict)

    async def publish(self, channel: str, message: str | bytes) -> int:
        bucket = self.published.setdefault(channel, [])
        bucket.append(message.decode() if isinstance(message, bytes) else message)
        return 1


@dataclass
class _RecordingArqPool:
    enqueued: list[tuple[str, tuple[object, ...], dict[str, object]]] = field(default_factory=list)

    async def enqueue_job(self, name: str, *args: object, **kwargs: object) -> object:
        self.enqueued.append((name, args, kwargs))
        return MagicMock()


@dataclass
class _SessionState:
    """跨调用的_per_call _FakeSession实例共享的可变状态."""

    run_step: RunStep | None = None
    run: Run | None = None
    case: TestCase | None = None
    suite: Suite | None = None
    project: Project | None = None
    integrations: list[Integration] = field(default_factory=list)
    inserted_defects: list[Defect] = field(default_factory=list)
    written_audits: list[dict[str, object]] = field(default_factory=list)
    raise_integrity_on_flush: bool = False


class _FakeSession:
    """满足自动过滤器需求的内存中AsyncSession stub."""

    bind = None  # 此替身模拟 PostgreSQL 唯一索引。

    def __init__(self, state: _SessionState) -> None:
        self._state = state
        self.commit_count = 0
        self.rollback_count = 0

    async def get(self, model: type, id_: str) -> object | None:
        if model is RunStep:
            return self._state.run_step
        if model is Run:
            return self._state.run
        if model is TestCase:
            return self._state.case
        if model is Suite:
            return self._state.suite
        if model is Project:
            return self._state.project
        return None

    def add(self, instance: object) -> None:
        if isinstance(instance, Defect):
            # 在测试中镜像 `before_insert` 监听器的 public_id
            # 在测试中为公共标识符 `before_insert` 监听器镜像数据——实际监听器在刷新时运行，但我们的会话模拟提前终止方言处理，因此需要人工指定一个值。
            # 在内存中反向记录账务以使去重测试看不到任何行。
            if not instance.public_id:
                object.__setattr__(
                    instance, "public_id", f"SUIT-{len(self._state.inserted_defects) + 1}"
                )
            if not instance.id:
                object.__setattr__(instance, "id", f"def_{len(self._state.inserted_defects) + 1}")
            self._state.inserted_defects.append(instance)

    async def flush(self) -> None:
        if self._state.raise_integrity_on_flush:
            raise IntegrityError(
                statement="INSERT INTO defects",
                params={},
                orig=Exception("uq_defects_auto_dedup violation"),
            )

    async def rollback(self) -> None:
        self.rollback_count += 1
        # 反向内存记账，使去重测试看不到任何行。
        if self._state.inserted_defects:
            self._state.inserted_defects.pop()

    async def commit(self) -> None:
        self.commit_count += 1

    async def refresh(self, _instance: object) -> None:
        return None

    async def scalars(self, _stmt: object) -> _ScalarsResult:
        return _ScalarsResult(self._state.integrations)


@dataclass
class _ScalarsResult:
    rows: list[Integration]

    def all(self) -> list[Integration]:
        return list(self.rows)


def _session_factory(state: _SessionState) -> Callable[[], Any]:
    @asynccontextmanager
    async def factory() -> AsyncIterator[_FakeSession]:
        yield _FakeSession(state)

    return factory


def _make_case(
    *,
    case_id: str = "case_1",
    public_id: str = "TC-42",
    suite_id: str = "suite_1",
    priority: Priority = Priority.P1,
) -> TestCase:
    case = TestCase(
        id=case_id,
        suite_id=suite_id,
        public_id=public_id,
        name="login happy path",
        source=CaseSource.MANUAL,
        status=CaseStatus.ACTIVE,
        priority=priority,
    )
    return case


def _make_run_step(
    *,
    run_step_id: str = "rs_1",
    run_id: str = "run_1",
    case_id: str = "case_1",
    outcome: StepOutcome = StepOutcome.FAIL,
    stderr: str | None = "ECONNREFUSED 127.0.0.1:5432",
    error_message: str | None = "MCP_TOOL_FAILED: connection refused",
    step_order: int = 0,
) -> RunStep:
    rs = RunStep(
        id=run_step_id,
        run_id=run_id,
        case_id=case_id,
        step_order=step_order,
        outcome=outcome,
        stderr=stderr,
        stdout=None,
        error_message=error_message,
    )
    return rs


def _make_run(*, run_id: str = "run_1", project_id: str = "proj_1") -> Run:
    return Run(
        id=run_id,
        public_id="R-1",
        project_id=project_id,
        name="run",
        env="staging",
        trigger=RunTrigger.MANUAL,
        status=RunStatus.RUNNING,
    )


def _make_suite(*, suite_id: str = "suite_1", project_id: str = "proj_1") -> Suite:
    return Suite(id=suite_id, project_id=project_id, name="suite-1", order=0)


def _make_project(*, project_id: str = "proj_1", workspace_id: str = "ws_1") -> Project:
    return Project(id=project_id, workspace_id=workspace_id, slug="proj", name="proj")


def _make_slack_integration(*, workspace_id: str = "ws_1") -> Integration:
    return Integration(
        id="int_slack",
        workspace_id=workspace_id,
        kind=IntegrationKind.SLACK,
        name="Slack notifier",
        config={"default_for_notifications": True},
        status="active",
    )


def _make_jira_integration(*, workspace_id: str = "ws_1") -> Integration:
    return Integration(
        id="int_jira",
        workspace_id=workspace_id,
        kind=IntegrationKind.JIRA,
        name="Jira tracker",
        config={"default_for_issues": True},
        status="active",
    )


@pytest.fixture()
def state() -> _SessionState:
    return _SessionState(
        run_step=_make_run_step(),
        run=_make_run(),
        case=_make_case(),
        suite=_make_suite(),
        project=_make_project(),
    )


@pytest.fixture()
def redis() -> _RecordingRedis:
    return _RecordingRedis()


@pytest.fixture()
def arq() -> _RecordingArqPool:
    return _RecordingArqPool()


@pytest.fixture()
def filer(
    state: _SessionState,
    redis: _RecordingRedis,
    arq: _RecordingArqPool,
) -> DefectAutoFiler:
    return DefectAutoFiler(
        session_factory=_session_factory(state),
        publisher=redis,
        arq_pool=arq,
        categorizer=DefectCategorizer(),
    )


# --- 成功路径 -------------------------------------------------------------


@pytest.mark.asyncio
async def test_file_for_failed_step_inserts_defect_with_created_by_system(
    filer: DefectAutoFiler, state: _SessionState
) -> None:
    defect = await filer.file_for_failed_step("rs_1")
    assert defect is not None
    assert defect.created_by == "system"
    assert defect.run_id == "run_1"
    assert defect.test_case_id == "case_1"
    assert defect.agent_diagnosis_kind is DiagnosisKind.INFRA  # ECONNREFUSED → 基础设施
    assert defect.severity is Severity.HIGH  # P1 → 高优先级
    assert len(state.inserted_defects) == 1


@pytest.mark.asyncio
async def test_file_for_failed_step_emits_defect_created_ws_once(
    filer: DefectAutoFiler, redis: _RecordingRedis
) -> None:
    await filer.file_for_failed_step("rs_1")
    messages = redis.published.get("workspace:ws_1", [])
    assert len(messages) == 1
    payload = json.loads(messages[0])
    assert payload["event"] == "defect.created"
    assert payload["data"]["runId"] == "run_1"
    assert payload["data"]["kind"] == "INFRA"
    assert payload["data"]["severity"] == "HIGH"
    assert payload["data"]["createdBy"] == "system"


# --- 去重 -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_file_for_failed_step_dedup_returns_none_on_integrity_error(
    filer: DefectAutoFiler, state: _SessionState, redis: _RecordingRedis
) -> None:
    """对于相同的(run, case)第二次调用会返回uq_defects_auto_dedup → None."""
    state.raise_integrity_on_flush = True
    result = await filer.file_for_failed_step("rs_1")
    assert result is None
    # 没有缺陷记录；没有工作区广播（已在原始创建时广播）。
    # 原始创建).
    assert state.inserted_defects == []
    assert "workspace:ws_1" not in redis.published


@pytest.mark.asyncio
async def test_file_for_failed_step_returns_none_when_run_step_missing(
    filer: DefectAutoFiler, state: _SessionState
) -> None:
    state.run_step = None
    assert await filer.file_for_failed_step("rs_missing") is None
    assert state.inserted_defects == []


@pytest.mark.asyncio
async def test_file_for_failed_step_returns_none_when_case_missing(
    filer: DefectAutoFiler, state: _SessionState
) -> None:
    state.case = None
    assert await filer.file_for_failed_step("rs_1") is None


# --- 审计 -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_file_for_failed_step_writes_audit_with_kind_and_severity(
    monkeypatch: pytest.MonkeyPatch, filer: DefectAutoFiler
) -> None:
    """审计行携带(kind, severity, run_id, test_case_id)在元数据中."""
    captured: list[dict[str, object]] = []

    async def _capture(
        _session: object,
        *,
        workspace_id: str,
        user_id: str | None,
        action: str,
        resource_type: str,
        resource_id: str,
        metadata: dict[str, object] | None = None,
    ) -> None:
        captured.append(
            {
                "workspace_id": workspace_id,
                "user_id": user_id,
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "metadata": metadata,
            }
        )

    import divine_api.services.defect_auto_filer as mod

    monkeypatch.setattr(mod, "write_audit", _capture)
    await filer.file_for_failed_step("rs_1")
    audits = [a for a in captured if a["action"] == "defect.auto_filed"]
    assert len(audits) == 1
    meta = audits[0]["metadata"]
    assert isinstance(meta, dict)
    assert meta["kind"] == "INFRA"
    assert meta["severity"] == "HIGH"
    assert meta["run_id"] == "run_1"
    assert meta["test_case_id"] == "case_1"


# --- integrations / ARQ enqueue --------------------------------------------


@pytest.mark.asyncio
async def test_file_for_failed_step_with_no_integrations_persists_defect_no_enqueue(
    filer: DefectAutoFiler, state: _SessionState, arq: _RecordingArqPool
) -> None:
    """没有激活的集成 → 缺陷持久化，没有生成ARQ任务."""
    state.integrations = []
    defect = await filer.file_for_failed_step("rs_1")
    assert defect is not None
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_file_for_failed_step_slack_only_enqueues_send_slack_only(
    filer: DefectAutoFiler, state: _SessionState, arq: _RecordingArqPool
) -> None:
    state.integrations = [_make_slack_integration()]
    await filer.file_for_failed_step("rs_1")
    names = [name for name, _, _ in arq.enqueued]
    assert names == ["send_slack_notification"]
    _, _, kwargs = arq.enqueued[0]
    assert kwargs["integration_id"] == "int_slack"
    assert "defect_id" in kwargs


@pytest.mark.asyncio
async def test_file_for_failed_step_both_integrations_enqueues_both_jobs(
    filer: DefectAutoFiler, state: _SessionState, arq: _RecordingArqPool
) -> None:
    state.integrations = [_make_jira_integration(), _make_slack_integration()]
    await filer.file_for_failed_step("rs_1")
    names = [name for name, _, _ in arq.enqueued]
    assert sorted(names) == sorted(["file_external_issue", "send_slack_notification"])


@pytest.mark.asyncio
async def test_file_for_failed_step_skips_slack_when_default_for_notifications_false(
    filer: DefectAutoFiler, state: _SessionState, arq: _RecordingArqPool
) -> None:
    slack = _make_slack_integration()
    slack.config = {"default_for_notifications": False}
    state.integrations = [slack]
    await filer.file_for_failed_step("rs_1")
    assert arq.enqueued == []


# --- 分类器投影 -------------------------------------------------------------


def test_categorized_defect_namedtuple_shape() -> None:
    cd = CategorizedDefect(
        title="t",
        description="d",
        severity=Severity.LOW,
        diagnosis_kind=DiagnosisKind.FLAKE,
        labels=["l"],
        metadata={"k": "v"},
    )
    assert cd.title == "t"
    assert cd.severity is Severity.LOW
    assert cd.metadata == {"k": "v"}


# --- 最后防线 --------------------------------------------------------------


@pytest.mark.asyncio
async def test_file_for_failed_step_swallows_unexpected_exception(
    redis: _RecordingRedis, arq: _RecordingArqPool
) -> None:
    """爆炸性的session_factory必须不会抛出异常到调用者."""

    @asynccontextmanager
    async def boom() -> AsyncIterator[object]:
        raise RuntimeError("synthetic db blackout")
        yield  # pragma: no cover — 需要为生成器类型

    filer = DefectAutoFiler(
        session_factory=boom,  # type: ignore[arg-type]
        publisher=redis,
        arq_pool=arq,
        categorizer=DefectCategorizer(),
    )
    # 契约：返回 `None` 而不是传播异常。
    assert await filer.file_for_failed_step("rs_x") is None


# --- target_kind 默认值 -------------------------------------------------


def test_run_step_target_kind_helper_smoke() -> None:
    """确认测试fixture构建了一个具有正确枚举的RunStep。

    严密地将fixture构建器耦合到生产枚举表面，因此枚举重命名会在本测试集中显示，而不是在运行时显示。
    """
    rs = _make_run_step()
    assert rs.outcome is StepOutcome.FAIL
    assert _make_case(priority=Priority.P0).priority is Priority.P0
    # 目标类型合理性 — 验证测试导入满足类型检查器。
    assert TargetKind.FE_WEB.value == "FE_WEB"


# --- M3-11 LLM诊断路径 ----------------------------------------------


@pytest.mark.asyncio
async def test_file_for_failed_step_uses_llm_diagnosis_when_diagnoser_present(
    state: _SessionState, redis: _RecordingRedis, arq: _RecordingArqPool
) -> None:
    """硬编码的诊断器取代了正则表达式桶：kind + confidence + text."""
    from divine_api.services.defect_auto_filer import LlmDiagnosis

    captured: dict[str, object] = {}

    async def stub_diagnoser(session: object, workspace_id: str, evidence: str) -> LlmDiagnosis:
        captured["workspace_id"] = workspace_id
        captured["evidence"] = evidence
        return LlmDiagnosis(
            kind=DiagnosisKind.REGRESSION, confidence=0.91, text="Null guard removed in abc123"
        )

    filer = DefectAutoFiler(
        session_factory=_session_factory(state),
        publisher=redis,
        arq_pool=arq,
        categorizer=DefectCategorizer(),
        diagnoser=stub_diagnoser,
    )
    defect = await filer.file_for_failed_step("rs_1")
    assert defect is not None
    # ECONNREFUSED 通过正则表达式会归类为 INFRA；LLM 优先级覆盖为 REGRESSION。
    assert defect.agent_diagnosis_kind is DiagnosisKind.REGRESSION
    assert defect.agent_confidence == pytest.approx(0.91)
    assert defect.agent_diagnosis is not None
    assert "Null guard removed" in defect.agent_diagnosis
    assert captured["workspace_id"] == "ws_1"
    assert "Stderr" in str(captured["evidence"]) or "Error" in str(captured["evidence"])


@pytest.mark.asyncio
async def test_file_for_failed_step_falls_back_to_regex_when_diagnoser_returns_none(
    state: _SessionState, redis: _RecordingRedis, arq: _RecordingArqPool
) -> None:
    """诊断器返回None（没有LLM）→ 正则表达式桶，没有存储置信度."""

    async def none_diagnoser(session: object, workspace_id: str, evidence: str) -> None:
        return None

    filer = DefectAutoFiler(
        session_factory=_session_factory(state),
        publisher=redis,
        arq_pool=arq,
        categorizer=DefectCategorizer(),
        diagnoser=none_diagnoser,
    )
    defect = await filer.file_for_failed_step("rs_1")
    assert defect is not None
    assert defect.agent_diagnosis_kind is DiagnosisKind.INFRA  # 正则表达式路径
    assert defect.agent_confidence is None
    assert defect.agent_diagnosis is None


@pytest.mark.asyncio
async def test_llm_diagnoser_skips_model_call_when_llm_not_validated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """激活但从未验证的LLM配置尚未准备好：没有提供者，没有调用."""
    from divine_api.services import defect_auto_filer, llm_credentials
    from divine_db.repositories import llm_configs

    class _Repo:
        def __init__(self, _session: object) -> None: ...

        async def get_active(self, _workspace_id: str) -> object:
            return MagicMock(last_validated_at=None, model="m")

    provider_calls: list[object] = []

    async def _provider(_session: object, config: object) -> object:
        provider_calls.append(config)
        raise AssertionError("provider must not be built for an unvalidated LLM")

    monkeypatch.setattr(llm_configs, "LLMConfigRepo", _Repo)
    monkeypatch.setattr(llm_credentials, "provider_for_config", _provider)

    diagnose = defect_auto_filer.build_llm_diagnoser()
    assert await diagnose(MagicMock(), "ws-1", "TypeError at checkout") is None
    assert provider_calls == []


@pytest.mark.asyncio
async def test_runner_diagnosis_rejects_unverified_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    from divine_agent.providers.base import CompletionResult
    from divine_agent.providers.mock import MockProvider
    from divine_api.services import defect_auto_filer, llm_credentials
    from divine_db.repositories.llm_configs import LLMConfigRepo

    provider = MockProvider(scripted=[CompletionResult(model="mock",content=(
        '{"category":"REGRESSION","confidence":0.9,"root_cause":"Commit changed ok to broken",'
        '"suggested_fix":"Revert commit","evidence_quote":"jsonpath $.status","change_quote":"commit"}'
    ))])
    monkeypatch.setattr(LLMConfigRepo,"get_active",AsyncMock(return_value=MagicMock(model="mock")))
    monkeypatch.setattr(llm_credentials,"provider_for_config",AsyncMock(return_value=provider))
    diagnose=defect_auto_filer.build_llm_diagnoser()
    result=await diagnose(MagicMock(),"ws-1","jsonpath $.status: 'ok' != 'broken'")
    assert result and result.kind == DiagnosisKind.MANUAL_TRIAGE and result.confidence == 0
    assert "commit" not in result.text.lower()
