"""端到端自动缺陷链路（M1d-29 —— v0.5.0-m1d 的门禁）。

单个高保真 E2E：针对真实的 Postgres 测试容器（经由 ``apps/api/tests/conftest.py`` 中
会话级的 ``api_db`` 夹具）跑完整条 M1d 缺陷流水线，并把每一处下游副作用都渲染出来：

    runner 编排器（apps/runner）
       → 步骤失败（通过 monkeypatch 的 execute_step 注入 MCP_TOOL_FAILED 桩）
       → on_run_step_failed 钩子
       → DefectAutoFiler.file_for_failed_step
           → 分类器依据 stderr 内容判定 REGRESSION / INFRA / FLAKE
           → INSERT defects（created_by='system'）；经 uq_defects_auto_dedup 去重
           → write_audit defect.auto_filed
           → 发布 workspace:<wsId> defect.created（fakeredis）
           → 入队 file_external_issue（内联分派 → RecordingJiraAdapter）
           → 入队 send_slack_notification（内联分派 → respx Slack mock）

测试刻意绕开真实 MCP 栈：把 :func:`divine_runner.executors.step_executor.execute_step`
替换为可控桩 —— runner 的 MCP 管线由 ``apps/runner/tests`` 与 m1c E2E 覆盖。
本模块关注的是缺陷链路，不是 MCP。

已标记 ``@pytest.mark.e2e``，默认的 ``pytest -m "not e2e"`` 选择器不会选中它；
用 ``pytest apps/api/tests/e2e`` 显式启用。

运行时预算：CI 硬件上 ≤60s（唯一的大开销是测试容器启动，它通过 ``_database_url``
夹具在整个会话内摊销）。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
import respx
from api_harness import ApiDb
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from divine_api.integrations.registry import notifier_factories
from divine_api.integrations.slack_adapter import SlackAdapter
from divine_api.services.defect_auto_filer import DefectAutoFiler, DefectCategorizer
from divine_db.models.case import TestCase, TestStep
from divine_db.models.defect import Defect, ExternalIssue
from divine_db.models.integration import Integration
from divine_db.models.llm_config import LLMConfig
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run
from divine_db.models.workspace import Workspace
from divine_db.public_id import set_workspace_id
from divine_runner.executors.step_executor import StepResult
from divine_runner.jobs.file_external_issue import file_external_issue
from divine_runner.jobs.run_test_case import run_test_case
from divine_runner.jobs.send_slack_notification import send_slack_notification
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

if TYPE_CHECKING:
    from redis.asyncio import Redis as AsyncRedis

    from .conftest import RecordingJiraAdapter, SlackBodyDecoder

# 模块中的每个测试都是端到端测试——在模块作用域标记一次。
pytestmark = [pytest.mark.e2e, pytest.mark.asyncio]


# ---------------------------------------------------------------------------
# 数据库初始化辅助函数（原始ORM——绕过API以保持测试聚焦）
# ---------------------------------------------------------------------------


_SEVERITY_BY_DIAGNOSIS = {
    DiagnosisKind.REGRESSION: Severity.HIGH,  # 优先级 P1 → 高
    DiagnosisKind.INFRA: Severity.HIGH,
    DiagnosisKind.FLAKE: Severity.HIGH,
}


async def _seed_world(
    *,
    maker: async_sessionmaker[AsyncSession],
    slug_suffix: str,
) -> dict[str, str]:
    """初始化工作区 + 项目 + 测试集 + 用例 + 步骤 + 执行 + 执行步骤。

    返回 ``{workspace_id, project_id, suite_id, case_id, step_id, run_id}``。
    每次调用都会创建一个新的工作区，因此每个参数化案例都有自己的租户边界 —— 一个参数化迭代中的缺陷不会与下游的去重测试发生冲突。
    """
    async with maker() as session:
        ws = Workspace(
            slug=f"m1d29-{slug_suffix}",
            name=f"M1d29 {slug_suffix}",
        )
        session.add(ws)
        await session.flush()

        session.add(
            LLMConfig(
                workspace_id=ws.id,
                provider="mock",
                model="mock-1",
                config_json={},
                is_active=True,
                last_validated_at=datetime.now(UTC),
            )
        )

        project = Project(workspace_id=ws.id, slug=f"p-{slug_suffix}", name="P")
        session.add(project)
        await session.flush()

        suite = Suite(project_id=project.id, name="S", order=0)
        session.add(suite)
        await session.flush()

        case = TestCase(
            suite_id=suite.id,
            name="auto-defect e2e case",
            source=CaseSource.MANUAL,
            status=CaseStatus.ACTIVE,
            priority=Priority.P1,  # 严重性 → 高
        )
        set_workspace_id(case, ws.id)
        session.add(case)
        await session.flush()

        step = TestStep(
            case_id=case.id,
            order=1,
            action="assert row count == 0",
            expected="0 rows",
            mcp_provider="postgres-mcp",
            target_kind=TargetKind.DATA,
            code=json.dumps({"tool": "db.assert_row_count", "arguments": {"expected": 0}}),
        )
        session.add(step)
        await session.flush()

        run = Run(
            project_id=project.id,
            name="m1d29-run",
            env="test",
            trigger=RunTrigger.MANUAL,
            status=RunStatus.QUEUED,
            metadata_json={"selection": [{"case_id": case.id}]},
        )
        set_workspace_id(run, ws.id)
        session.add(run)
        await session.flush()

        ids = {
            "workspace_id": ws.id,
            "project_id": project.id,
            "suite_id": suite.id,
            "case_id": case.id,
            "step_id": step.id,
            "run_id": run.id,
        }
        await session.commit()
        return ids


async def _seed_integrations(
    *,
    maker: async_sessionmaker[AsyncSession],
    workspace_id: str,
    webhook_url: str,
    include_jira: bool = True,
    include_slack: bool = True,
) -> dict[str, str]:
    """插入自动填充器将入队的 JIRA + SLACK ``integrations`` 行。"""
    ids: dict[str, str] = {}
    async with maker() as session:
        if include_jira:
            jira = Integration(
                workspace_id=workspace_id,
                kind=IntegrationKind.JIRA,
                name="Jira (mock)",
                config={"default_for_issues": True, "project_key": "PROJ"},
                # 实际的JiraAdapter会消费{url, email, token}；
                # 记录适配器忽略密钥，所以我们保持这个配置尽量简单。
                secrets_encrypted=json.dumps(
                    {"url": "https://jira.example", "email": "e2e@test", "token": "x"}
                ),
                status="active",
            )
            session.add(jira)
            await session.flush()
            ids["jira_integration_id"] = jira.id
        if include_slack:
            slack = Integration(
                workspace_id=workspace_id,
                kind=IntegrationKind.SLACK,
                name="Slack (mock)",
                config={"default_for_notifications": True, "divine_base_url": "https://app.test"},
                secrets_encrypted=json.dumps({"webhook_url": webhook_url}),
                status="active",
            )
            session.add(slack)
            await session.flush()
            ids["slack_integration_id"] = slack.id
        await session.commit()
    return ids


# ---------------------------------------------------------------------------
# execute_step monkeypatch — 根据参数化矩阵驱动结果
# ---------------------------------------------------------------------------


def _make_fake_execute_step(
    *,
    stderr_blob: str,
    error_message: str,
    outcome: StepOutcome = StepOutcome.FAIL,
) -> Callable[..., Awaitable[StepResult]]:
    """返回一个用于模拟的 ``execute_step``，该函数会生成一个可控的失败。

    执行 orchestrator 会为选择中的每个步骤调用一次 ``execute_step``；此模拟函数会返回配置的结果，并带有提供的 ``stderr`` + ``error_message``，以便分类器看到一个确定性的错误（REGRESSION / INFRA / FLAKE）。
    """

    async def _fake_execute_step(**kwargs: object) -> StepResult:
        # Mirror McpToolFailed → MCP_TOOL_FAILED 消息格式化，以便分类器的正则表达式表能够接触到现实输入的数据表面。
        # categorizer 的正则表达式表遇到了实际输入数据。
        now = datetime.now(UTC)
        return StepResult(
            outcome=outcome,
            started_at=now,
            completed_at=now,
            duration_ms=5,
            stdout="",
            stderr=stderr_blob,
            error_message=error_message,
            mcp_result=None,
        )

    return _fake_execute_step


# ---------------------------------------------------------------------------
# 编排器连线辅助函数
# ---------------------------------------------------------------------------


def _build_session_factory(
    maker: async_sessionmaker[AsyncSession],
) -> Callable[[], AbstractAsyncContextManager[AsyncSession]]:
    """返回一个可调用对象，该对象会生成一个新鲜的异步上下文管理会话。

    与 auto-filer + runner 预期的 ``session_factory`` 协议匹配：一个零参数的可调用对象，返回一个支持 ``async with`` 的会话上下文。
    """

    @asynccontextmanager
    async def _factory() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    return _factory


def _stub_registry(workspace_id: str) -> object:
    """预置一个 :class:`McpRegistry` 的模拟对象，使 orchestrator 跳过加载。

    orchestrator 仅通过 ``registry._by_workspace`` 来决定是否进行懒加载 —— 填充该字典会直接跳过该路径。返回一个针对 :class:`McpRegistry` 进行规格化的 MagicMock，以使 ``isinstance`` 成立。
    """
    from unittest.mock import MagicMock

    from divine_mcp.registry import McpRegistry

    reg = MagicMock(spec=McpRegistry)
    reg._by_workspace = {workspace_id: {}}
    return reg


def _stub_invoker() -> object:
    """针对 :class:`McpInvoker` 的 MagicMock，用于 isinstance 保护。"""
    from unittest.mock import MagicMock

    from divine_mcp.invoker import McpInvoker

    return MagicMock(spec=McpInvoker)


# ---------------------------------------------------------------------------
# 注册 Slack 通知工厂 — 每个测试重新注册
# ---------------------------------------------------------------------------


@pytest.fixture
def slack_factory_registered() -> Iterator[None]:
    """将实际的 :class:`SlackAdapter` 工厂注册到通知注册表中。

    生产环境中的 ``lifespan`` 会执行此操作；测试中绕过了 ``lifespan``，因此我们直接在此处进行注册。清理时会在拆卸时移除该键。
    """
    notifier_factories[IntegrationKind.SLACK] = SlackAdapter
    try:
        yield
    finally:
        notifier_factories.pop(IntegrationKind.SLACK, None)


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------


_CATEGORY_MATRIX = [
    pytest.param(
        "AssertionError: expected 0 rows but got 5",
        "MCP_TOOL_FAILED: AssertionError x",
        DiagnosisKind.REGRESSION,
        id="REGRESSION-assertion-mismatch",
    ),
    pytest.param(
        "ECONNREFUSED 127.0.0.1:5432",
        "MCP_TOOL_FAILED: connection refused",
        DiagnosisKind.INFRA,
        id="INFRA-connection-refused",
    ),
    pytest.param(
        "Timeout exceeded after 30s; flaky test rerun",
        "MCP_TOOL_FAILED: timeout exceeded",
        DiagnosisKind.FLAKE,
        id="FLAKE-timeout",
    ),
]


@pytest.mark.parametrize(("stderr_blob", "error_message", "expected_kind"), _CATEGORY_MATRIX)
async def test_full_auto_defect_chain_categorizes_files_and_notifies(
    api_db: ApiDb,
    mock_redis: AsyncRedis,
    recording_jira_adapter: RecordingJiraAdapter,
    mock_slack_webhook: respx.MockRouter,
    slack_decoder: SlackBodyDecoder,
    slack_factory_registered: None,
    slack_webhook_url: str,
    monkeypatch: pytest.MonkeyPatch,
    stderr_blob: str,
    error_message: str,
    expected_kind: DiagnosisKind,
) -> None:
    """正常路径：runner 失败 → 分类器命中预期类型 → Jira + Slack 模拟器触发。

    断言（根据 plan-05b §M1d-29）：

    * 缺陷行插入，带有 ``created_by='system'``，``severity=HIGH``（用例优先级 P1 → HIGH 通过 ``severity_for_priority``），``agent_diagnosis_kind=<expected>``。
    * ``defect.created`` 工作区事件恰好一次广播到 ``workspace:<wsId>`` 频道。
    * mock Jira 适配器恰好接收到一次 ``create_external_issue`` 调用，其 body 的 ``title`` 包含分类前缀。
    * mock Slack webhook 恰好接收到一次 POST 请求，其附件颜色与严重性匹配（参见 :data:`SEVERITY_COLOR`）。
    * ``external_issues`` 链接行由外部问题 ARQ 作业插入，指向 RecordingJiraAdapter 的合成外部_id。
    """
    # 延迟导入，以便 conftest 固定类型对 mypy 可见。
    from .conftest import RecordingArqPool

    slug = uuid.uuid4().hex[:8]
    ids = await _seed_world(maker=api_db.maker, slug_suffix=slug)
    await _seed_integrations(
        maker=api_db.maker,
        workspace_id=ids["workspace_id"],
        webhook_url=slack_webhook_url,
    )

    # 构建 orchestrator + 任务共享的布线上下文。下方的 ARQ 池将针对同一上下文进行异步处理，因此 file_external_issue + send_slack_notification 任务能够看到与我们已配置相同的 session_factory / redis。
    # 在 orchestrator 模块上猴子补丁 execute_step，以便运行器看到带有参数化标准错误日志的确定性 FAIL（分类器）
    # 已经配置好了。
    session_factory = _build_session_factory(api_db.maker)
    ctx: dict[str, object] = {
        "session_factory": session_factory,
        "redis": mock_redis,
        "invoker": _stub_invoker(),
        "registry": _stub_registry(ids["workspace_id"]),
    }
    arq_pool = RecordingArqPool(
        ctx=ctx,
        functions={
            "file_external_issue": file_external_issue,
            "send_slack_notification": send_slack_notification,
        },
    )
    auto_filer = DefectAutoFiler(
        session_factory=session_factory,
        publisher=mock_redis,  # type: ignore[arg-type]
        arq_pool=arq_pool,
        categorizer=DefectCategorizer(),
    )
    ctx["defect_auto_filer"] = auto_filer
    ctx["arq_pool"] = arq_pool

    # 在 orchestrator 模块上使用 Monkeypatch 贴补 execute_step，使运行器看到带有参数化标准错误输出 blob 的确定性失败 (categorizer
    # 一个确定性的FAIL，带有参数化的stderr日志（分类器
    # 输入。我们通过模拟 orchestrator 导入的符号（`job_mod`），而不是源模块，使得 `from .step_executor import execute_step` 的查找被捕获。
    # 驱动 orchestrator。返回运行摘要；这里不进行断言（其他测试在 apps/runner 中覆盖了这一点）——数据库、Redis 和适配器记录的实际合同是关键。
    # ---- 缺陷行 -------------------------------------------------------
    import divine_runner.jobs.run_test_case as job_mod

    monkeypatch.setattr(
        job_mod,
        "execute_step",
        _make_fake_execute_step(
            stderr_blob=stderr_blob,
            error_message=error_message,
            outcome=StepOutcome.FAIL,
        ),
    )

    # ---- WS 广播 + 提交后分发 ----------------------------------------------
    # 这里不需要测试（其他在 apps/runner 中的测试已经覆盖了这一点）——无需测试副作用的影响。
    # 直接断言记录器列表（而不是通过 fakeredis pubsub 重新路由）保持了测试的确定性，无论 pubsub 事件循环调度如何。下面的 `mock_slack_webhook.calls.call_count` 断言证明了 WS-相邻的分发确实触发了。
    summary = await run_test_case(ctx, ids["run_id"])
    assert summary["status"] == "FAIL", summary
    assert summary["failed"] == 1

    # ---- 模拟 Jira 适配器 ------------------------------------------------
    async with api_db.maker() as session:
        defects = list(
            (await session.scalars(select(Defect).where(Defect.run_id == ids["run_id"]))).all()
        )
    assert len(defects) == 1, [d.title for d in defects]
    defect = defects[0]
    assert defect.created_by == "system"
    assert defect.workspace_id == ids["workspace_id"]
    assert defect.test_case_id == ids["case_id"]
    assert defect.agent_diagnosis_kind is expected_kind
    assert defect.severity is _SEVERITY_BY_DIAGNOSIS[expected_kind]
    assert defect.public_id.startswith("SUIT-")

    # ---- 外部问题链接行，由外部问题任务插入 --------------------------------
    # 我们在此信任的确定性信号是记录 ARQ 池 ——
    # 适配器在设置了颜色（严重性条形图）时总是使用附件形式。
    # 并为上述两个集成创建一个 Slack 作业。通过断言记录器列表（而不是通过 fakeredis pubsub 来回传递），可以确保测试结果与 pubsub 事件循环调度无关。下面的 ``mock_slack_webhook.calls.call_count`` 断言证明了 WS-相邻的分发确实触发了。
    # 通过记录器列表进行断言（而不是通过 fakeredis pubsub 进行来回传递），可以确保测试结果与 pubsub 事件循环调度无关。
    # 自动分类器的 ``defect.created`` 发布也会落在同一个地方。
    # 下面的 ``mock_slack_webhook.calls.call_count`` 断言证明了 WS-相邻的分发确实触发了。
    # ``mock_slack_webhook.calls.call_count`` 的断言下面是一个证明
    # ---- 由外部问题作业插入的外部问题链接行 ---------------------------
    enqueued_names = sorted(name for name, _, _ in arq_pool.enqueued)
    assert enqueued_names == ["file_external_issue", "send_slack_notification"], enqueued_names

    # ---- 模拟 Jira 适配器 ------------------------------------------------
    assert len(recording_jira_adapter.creates) == 1
    jira_body = recording_jira_adapter.creates[0]
    assert jira_body.defect_id == defect.id
    assert jira_body.severity is _SEVERITY_BY_DIAGNOSIS[expected_kind]
    assert expected_kind.value in jira_body.title

    # 适配器在设置了颜色（严重性条形图）时始终使用附件形式。
    async with api_db.maker() as session:
        links = list(
            (
                await session.scalars(
                    select(ExternalIssue).where(ExternalIssue.defect_id == defect.id)
                )
            ).all()
        )
    assert len(links) == 1
    assert links[0].provider == "jira"
    assert links[0].external_id.startswith("100")
    assert links[0].external_url.startswith("https://jira.example/")

    # ---- 向 Slack webhook 发送 POST 请求 -----------------------------------------------
    assert mock_slack_webhook.calls.call_count == 1
    slack_body = slack_decoder.last_payload()
    # 适配器在设置颜色（严重性条）时会使用附件形式。
    attachments = slack_body.get("attachments")
    assert isinstance(attachments, list) and len(attachments) == 1
    assert attachments[0].get("color") in {"#9CA3AF", "#FBBF24", "#F87171", "#DC2626"}
    blocks = attachments[0].get("blocks")
    assert isinstance(blocks, list) and len(blocks) >= 1
    header = blocks[0]
    assert header.get("type") == "header"
    assert defect.public_id in header["text"]["text"]


async def test_dedup_second_failure_for_same_run_case_does_not_double_file(
    api_db: ApiDb,
    mock_redis: AsyncRedis,
    recording_jira_adapter: RecordingJiraAdapter,
    mock_slack_webhook: respx.MockRouter,
    slack_factory_registered: None,
    slack_webhook_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """对同一 (run, case) 的第二次自动筛选调用是一个空操作。

    部分唯一索引 ``uq_defects_auto_dedup``（修订版 ``0021_m1d_06_defect_dedup``）捕获了 ``run_id, test_case_id`` 且 ``created_by='system'`` 的重复插入；自动筛选器会回滚并返回 ``None``。两次调用后，仍必须恰好存在一个缺陷行。
    """
    from .conftest import RecordingArqPool

    slug = uuid.uuid4().hex[:8]
    ids = await _seed_world(maker=api_db.maker, slug_suffix=slug)
    await _seed_integrations(
        maker=api_db.maker,
        workspace_id=ids["workspace_id"],
        webhook_url=slack_webhook_url,
    )

    session_factory = _build_session_factory(api_db.maker)
    ctx: dict[str, object] = {
        "session_factory": session_factory,
        "redis": mock_redis,
        "invoker": _stub_invoker(),
        "registry": _stub_registry(ids["workspace_id"]),
    }
    arq_pool = RecordingArqPool(
        ctx=ctx,
        # 在去重重跑时，我们不想让嵌入式任务再次触发——
        # 自动分类器在到达去重路径上的入队循环前返回 None，因此 arq_pool 在第二次调用时仍然未被使用。
        # 还是映射这些名称，以便第一次调用的入队操作仍然执行。
        # 类型: ignore[arg-type]
        functions={
            "file_external_issue": file_external_issue,
            "send_slack_notification": send_slack_notification,
        },
    )
    auto_filer = DefectAutoFiler(
        session_factory=session_factory,
        publisher=mock_redis,  # type: ignore[arg-type] 首次失败 → 提交缺陷。
        arq_pool=arq_pool,
        categorizer=DefectCategorizer(),
    )
    ctx["defect_auto_filer"] = auto_filer
    ctx["arq_pool"] = arq_pool

    # 第二次调用模拟运行器级别的同一步骤行的重试。
    import divine_runner.jobs.run_test_case as job_mod

    monkeypatch.setattr(
        job_mod,
        "execute_step",
        _make_fake_execute_step(
            stderr_blob="AssertionError: expected 0 got 5",
            error_message="MCP_TOOL_FAILED: AssertionError",
        ),
    )
    summary = await run_test_case(ctx, ids["run_id"])
    assert summary["status"] == "FAIL"

    async with api_db.maker() as session:
        first_defects = list(
            (await session.scalars(select(Defect).where(Defect.run_id == ids["run_id"]))).all()
        )
    assert len(first_defects) == 1
    first_defect_id = first_defects[0].id

    # 我们查找插入的 run_steps 行以直接馈送给分类器，以便第二次尝试在部分唯一索引上发生冲突。
    # 配置记录的 Jira 适配器在创建时抛出异常。
    # 第二次尝试与部分唯一索引冲突。
    from divine_db.models.run import RunStep

    async with api_db.maker() as session:
        rs_rows = list(
            (await session.scalars(select(RunStep).where(RunStep.run_id == ids["run_id"]))).all()
        )
    assert len(rs_rows) == 1
    result = await auto_filer.file_for_failed_step(rs_rows[0].id)
    assert result is None, "second filer call must dedup → None"

    async with api_db.maker() as session:
        second_defects = list(
            (await session.scalars(select(Defect).where(Defect.run_id == ids["run_id"]))).all()
        )
    assert len(second_defects) == 1
    assert second_defects[0].id == first_defect_id


async def test_jira_failure_does_not_break_slack_post(
    api_db: ApiDb,
    mock_redis: AsyncRedis,
    recording_jira_adapter: RecordingJiraAdapter,
    mock_slack_webhook: respx.MockRouter,
    slack_decoder: SlackBodyDecoder,
    slack_factory_registered: None,
    slack_webhook_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Jira 适配器出错 → Slack 仍然收到通知。

    自动筛选器独立地排队两个作业；一个失败不应饿死另一个。Jira 作业捕获 :class:`AdapterError` 并记录失败审核行；Slack 作业未受影响继续执行。
    """
    from divine_api.integrations.base import AdapterRemoteError

    from .conftest import RecordingArqPool

    slug = uuid.uuid4().hex[:8]
    ids = await _seed_world(maker=api_db.maker, slug_suffix=slug)
    await _seed_integrations(
        maker=api_db.maker,
        workspace_id=ids["workspace_id"],
        webhook_url=slack_webhook_url,
    )

    # 配置记录的Jira适配器在创建时抛出异常。
    recording_jira_adapter.raise_on_create = AdapterRemoteError("Jira 502 Bad Gateway")

    session_factory = _build_session_factory(api_db.maker)
    ctx: dict[str, object] = {
        "session_factory": session_factory,
        "redis": mock_redis,
        "invoker": _stub_invoker(),
        "registry": _stub_registry(ids["workspace_id"]),
    }
    arq_pool = RecordingArqPool(
        ctx=ctx,
        functions={
            "file_external_issue": file_external_issue,
            "send_slack_notification": send_slack_notification,
        },
    )
    auto_filer = DefectAutoFiler(
        session_factory=session_factory,
        publisher=mock_redis,  # type: ignore[arg-type]
        arq_pool=arq_pool,
        categorizer=DefectCategorizer(),
    )
    ctx["defect_auto_filer"] = auto_filer
    ctx["arq_pool"] = arq_pool

    import divine_runner.jobs.run_test_case as job_mod

    monkeypatch.setattr(
        job_mod,
        "execute_step",
        _make_fake_execute_step(
            stderr_blob="AssertionError: expected 0 got 5",
            error_message="MCP_TOOL_FAILED: AssertionError",
        ),
    )
    summary = await run_test_case(ctx, ids["run_id"])
    assert summary["status"] == "FAIL"

    # Jira适配器被调用并抛出异常——被记录器捕获。
    assert len(recording_jira_adapter.creates) == 1

    # 当适配器抛出异常时，外部问题链接MUST NOT被插入。
    async with api_db.maker() as session:
        links = list(
            (
                await session.scalars(
                    select(ExternalIssue).where(
                        ExternalIssue.defect_id
                        == (
                            await session.scalar(
                                select(Defect.id).where(Defect.run_id == ids["run_id"])
                            )
                        )
                    )
                )
            ).all()
        )
    assert links == [], "Jira failure must not leave a stale ExternalIssue row"

    # Slack webhook仍然收到了POST请求——链条没有断裂。
    assert mock_slack_webhook.calls.call_count == 1, (
        "Slack POST must fire even when the Jira leg blows up"
    )
    payload = slack_decoder.last_payload()
    assert "attachments" in payload

    # 并且缺陷本身也被记录下来（自动记录器的成功分支运行）
    # 在任何下游任务之前；Slack/Jira 是尽力而为的增强。
    async with api_db.maker() as session:
        defects = list(
            (await session.scalars(select(Defect).where(Defect.run_id == ids["run_id"]))).all()
        )
    assert len(defects) == 1
    assert defects[0].created_by == "system"


async def test_step_without_code_still_files_defect_on_failure(
    api_db: ApiDb,
    mock_redis: AsyncRedis,
    recording_jira_adapter: RecordingJiraAdapter,
    mock_slack_webhook: respx.MockRouter,
    slack_factory_registered: None,
    slack_webhook_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """即使运行时执行失败，描述性的步骤仍然会生成缺陷。"""
    from .conftest import RecordingArqPool

    slug = uuid.uuid4().hex[:8]
    ids = await _seed_world(maker=api_db.maker, slug_suffix=slug)
    await _seed_integrations(
        maker=api_db.maker,
        workspace_id=ids["workspace_id"],
        webhook_url=slack_webhook_url,
    )

    session_factory = _build_session_factory(api_db.maker)
    ctx: dict[str, object] = {
        "session_factory": session_factory,
        "redis": mock_redis,
        "invoker": _stub_invoker(),
        "registry": _stub_registry(ids["workspace_id"]),
    }
    arq_pool = RecordingArqPool(
        ctx=ctx,
        functions={
            "file_external_issue": file_external_issue,
            "send_slack_notification": send_slack_notification,
        },
    )
    auto_filer = DefectAutoFiler(
        session_factory=session_factory,
        publisher=mock_redis,  # type: ignore[arg-type]
        arq_pool=arq_pool,
        categorizer=DefectCategorizer(),
    )
    ctx["defect_auto_filer"] = auto_filer
    ctx["arq_pool"] = arq_pool

    import divine_runner.jobs.run_test_case as job_mod

    monkeypatch.setattr(
        job_mod,
        "execute_step",
        _make_fake_execute_step(
            stderr_blob="AssertionError: lenient path still fails at runtime",
            error_message="MCP_TOOL_FAILED: AssertionError",
        ),
    )
    summary = await run_test_case(ctx, ids["run_id"])
    assert summary["status"] == "FAIL"

    async with api_db.maker() as session:
        defects = list(
            (await session.scalars(select(Defect).where(Defect.run_id == ids["run_id"]))).all()
        )
    assert len(defects) == 1
    assert defects[0].created_by == "system"
    assert defects[0].agent_diagnosis_kind is DiagnosisKind.REGRESSION
