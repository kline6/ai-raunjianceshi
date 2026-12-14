"""divine_runner 测试套件共用的 fixture。

两个目标：
* 默认关闭 OTel，避免 BatchSpanProcessor 起一个后台线程，在 CI 里
  反复尝试向 ``localhost:4318`` 刷数据（与 ``apps/api/tests/conftest.py``
  同一套做法）。
* 用 :mod:`fakeredis` 提供一个内存 Redis stub，让 worker 启动 / 入队测试
  不需要真实的 broker。
* 提供 ``stub_ctx_with_run`` / ``stub_ctx_all_pass`` / ``stub_ctx_empty``
  三个 fixture 供 run orchestrator 测试使用 —— 它们注入假的 repo /
  invoker / publisher，于是 orchestrator 不接数据库也能端到端跑完。
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import MagicMock

if TYPE_CHECKING:
    from divine_mcp.registry import McpRegistry

import pytest
import pytest_asyncio
from fakeredis import aioredis as fake_aioredis
from redis.asyncio import Redis as AsyncRedis
from divine_mcp.errors import McpToolFailed
from divine_mcp.models import McpToolResult
from divine_shared.domain.enums import AutonomyLevel, RunStatus, StepOutcome, TargetKind

# 测试里默认禁用 OpenTelemetry exporter —— 防止 BatchSpanProcessor 线程
# 从导入期设置里泄漏出来。
os.environ.setdefault("DIVINE_OTEL_DISABLED", "true")


@pytest.fixture()
def clean_runner_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """清掉 ``DIVINE_*`` 环境变量，让 settings 测试看到默认值。

    想断言环境驱动取值的测试，在本 fixture 跑完后用
    :meth:`monkeypatch.setenv` 重新设上相关变量即可。
    """
    for key in list(os.environ):
        if key.startswith("DIVINE_"):
            monkeypatch.delenv(key, raising=False)
    yield


@pytest_asyncio.fixture()
async def fake_redis() -> AsyncIterator[AsyncRedis]:
    """worker / 入队测试用的内存异步 Redis stub。"""
    client = fake_aioredis.FakeRedis(decode_responses=False)
    try:
        yield client
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# run orchestrator 桩件
# ---------------------------------------------------------------------------


@dataclass
class _RecordingRedis:
    """把每次 ``publish`` 调用记录到 ``published[channel] -> list[message]``。"""

    published: dict[str, list[str]] = field(default_factory=dict)

    async def publish(self, channel: str, message: str | bytes) -> int:
        bucket = self.published.setdefault(channel, [])
        bucket.append(message.decode() if isinstance(message, bytes) else message)
        return 1


def _make_step(step_id: str, code: dict[str, Any] | None) -> MagicMock:
    """构造一个 TestStep 替身，供 orchestrator 读取属性。"""
    step = MagicMock()
    step.id = step_id
    step.code = json.dumps(code) if code is not None else None
    step.mcp_provider = "api-http-mcp"
    step.target_kind = TargetKind.BE_REST
    step.action = f"step {step_id}"
    return step


def _make_run(run_id: str = "run-1", project_id: str = "proj-1") -> MagicMock:
    """构造一个 Run 替身，带上 orchestrator 会读的那些列。"""
    run = MagicMock()
    run.id = run_id
    run.project_id = project_id
    run.triggered_by = "user-1"
    run.status = RunStatus.QUEUED
    return run


def _make_capability(workspace_id: str = "ws-1") -> MagicMock:
    """构造一个 WorkspaceCapability 替身。"""
    cap = MagicMock()
    cap.workspace_id = workspace_id
    cap.autonomy_level = AutonomyLevel.MANUAL
    cap.features_json = {}
    return cap


def _make_project(project_id: str = "proj-1", workspace_id: str = "ws-1") -> MagicMock:
    """构造一个 Project 替身，供 orchestrator 通过 ``session.get`` 查询。"""
    proj = MagicMock()
    proj.id = project_id
    proj.workspace_id = workspace_id
    return proj


class _FakeSession:
    """orchestrator 用的最简 SQLAlchemy AsyncSession 替身。

    orchestrator 会调 ``session.get(Project, project_id)`` 或 ``session.get(Run, run_id)``，
    并把 session 透传进（被我们 monkeypatch 的）repo 类。
    ``commit`` / ``flush`` 等其余方法都是记录型的 no-op。
    """

    def __init__(self, project: MagicMock, run: MagicMock | None = None) -> None:
        self._project = project
        self._run = run
        self.commits = 0

    async def get(self, model: object, _id: object) -> MagicMock | None:
        from divine_db.models.run import Run

        if model is Run:
            return self._run
        return self._project

    async def commit(self) -> None:
        self.commits += 1

    async def flush(self) -> None:
        return None

    def add(self, _instance: object) -> None:
        return None

    async def execute(self, _stmt: object) -> MagicMock:
        res = MagicMock()
        res.all.return_value = []
        return res


def _session_factory(project: MagicMock, run: MagicMock | None = None) -> Any:
    """返回一个可调用对象，每次调用都给出一份新的 session 上下文。"""

    @asynccontextmanager
    async def factory() -> AsyncIterator[_FakeSession]:
        yield _FakeSession(project, run=run)

    return factory


def _install_repo_stubs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    run: MagicMock | None,
    selection: list[tuple[str, int, MagicMock]],
    capability: MagicMock | None,
    inserted_steps: list[dict[str, object]],
) -> None:
    """对 orchestrator 会实例化的三个 repo 类做 monkeypatch。

    这些假实现不理会传入的 ``session`` —— 直接返回上面闭包里预先做好的
    数据。``inserted_steps`` 是被测断言用的列表（每次
    ``RunStepRepo.create_step`` 调用对应一条）。
    """

    class _FakeRunRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_with_selection(
            self, _run_id: str
        ) -> tuple[MagicMock | None, list[tuple[str, int, MagicMock]]]:
            return run, selection if run is not None else []

        async def get_by_id(self, _run_id: str) -> MagicMock | None:
            return run

        async def update_status(self, _run_id: str, status: RunStatus, **kwargs: object) -> None:
            if run is not None:
                run.status = status
            return None

    class _FakeWorkspaceCapRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get(self, _workspace_id: str) -> MagicMock | None:
            return capability

    class _FakeRunStepRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def create_step(self, **kwargs: object) -> MagicMock:
            row = MagicMock()
            row.id = f"rs-{len(inserted_steps)}"
            inserted_steps.append(kwargs)
            return row

    import divine_runner.jobs.run_test_case as job_mod

    monkeypatch.setattr(job_mod, "RunRepo", _FakeRunRepo)
    monkeypatch.setattr(job_mod, "WorkspaceCapabilityRepo", _FakeWorkspaceCapRepo)
    monkeypatch.setattr(job_mod, "RunStepRepo", _FakeRunStepRepo)

    async def _ready_translator(_session: object, *, workspace_id: str) -> MagicMock:
        return MagicMock(name=f"translator-{workspace_id}")

    monkeypatch.setattr(job_mod, "_build_translator", _ready_translator)


class _FakeRegistry:
    """最小的 :class:`McpRegistry` 替身。

    orchestrator 用 ``workspace_id in registry._by_workspace``
    判断是否需要懒加载 —— 提前把那个 dict 填好，
    就足以跳过加载路径。
    """

    def __init__(self, workspace_id: str = "ws-1") -> None:
        self._by_workspace: dict[str, dict[str, object]] = {workspace_id: {}}

    async def load_for_workspace(self, _session: object, _workspace_id: str) -> None:
        return None

    def register_provider(self, workspace_id: str, provider: object) -> None:
        if workspace_id not in self._by_workspace:
            self._by_workspace[workspace_id] = {}
        self._by_workspace[workspace_id][getattr(provider, "name", str(provider))] = provider


def _make_invoker(outcomes: list[str]) -> MagicMock:
    """按 step 顺序返回 ok 或抛 FAIL 的 invoker。

    ``outcomes`` 与选择顺序一一对应：``"PASS"`` / ``"FAIL"`` / ``"ERROR"``
    决定第 n 次调用做什么。这里用 ``MagicMock(spec=McpInvoker)``，于是
    orchestrator 的 ``isinstance`` 守卫能接受该桩件，我们不必手写
    invoker 的全套接线。
    """
    from divine_mcp.invoker import McpInvoker

    inv = MagicMock(spec=McpInvoker)
    state = {"i": 0}

    async def _invoke(
        *,
        explicit_provider: str,
        tool: str,
        arguments: dict[str, object],
        ctx: object,
    ) -> McpToolResult:
        if tool in ("browser_evaluate", "browser_take_screenshot"):
            return McpToolResult(ok=True, output={}, stdout="{}", duration_ms=10)
        idx = state["i"]
        state["i"] += 1
        outcome = outcomes[idx] if idx < len(outcomes) else "PASS"
        if outcome == "FAIL":
            raise McpToolFailed("Timeout waiting for locator('#submit')")
        return McpToolResult(ok=True, output={}, stdout="{}", duration_ms=10)

    inv.invoke = _invoke
    return inv


def _make_registry_instance(workspace_id: str = "ws-1") -> McpRegistry:
    """构造一个已预置 fixture 工作区的注册表。

    ``McpRegistry`` 能满足 orchestrator 的 ``isinstance`` 守卫；
    我们预置 ``_by_workspace``，
    让懒加载分支被短路掉。
    """
    from divine_mcp.registry import McpRegistry

    reg = McpRegistry()
    reg._by_workspace = {workspace_id: {}}
    return reg


def _build_ctx(
    monkeypatch: pytest.MonkeyPatch,
    *,
    outcomes: list[str],
    steps: list[MagicMock] | None = None,
    run: MagicMock | None = None,
    capability: MagicMock | None = None,
    use_default_run: bool = True,
) -> tuple[dict[str, object], _RecordingRedis, list[dict[str, object]]]:
    """为一次 orchestrator 运行组装完整的 ctx + 记录器 + steps 插入列表。

    ``use_default_run=False`` 表示不采用默认的 ``_make_run()`` 兜底，
    于是调用方可以传 ``run=None``
    来表达「run 缺失」这个场景。
    """
    if run is None and use_default_run:
        run = _make_run()
    capability = capability if capability is not None else _make_capability()
    if steps is None:
        steps = [_make_step(f"s{i}", {"tool": "t", "arguments": {}}) for i in range(len(outcomes))]
    selection: list[tuple[str, int, MagicMock]] = [
        ("case-1", idx, step) for idx, step in enumerate(steps)
    ]
    inserted_steps: list[dict[str, object]] = []
    project = _make_project()
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=capability,
        inserted_steps=inserted_steps,
    )
    redis_stub = _RecordingRedis()
    ctx: dict[str, object] = {
        "session_factory": _session_factory(project),
        "redis": redis_stub,
        "invoker": _make_invoker(outcomes),
        "registry": _make_registry_instance(),
        "_inserted_steps": inserted_steps,
    }
    return ctx, redis_stub, inserted_steps


@pytest.fixture()
def stub_ctx_with_run(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, object], _RecordingRedis]:
    """3 个 step：2 个 PASS + 1 个 FAIL —— orchestrator 的主力 fixture。"""
    ctx, redis_stub, _ = _build_ctx(monkeypatch, outcomes=["PASS", "PASS", "FAIL"])
    return ctx, redis_stub


@pytest.fixture()
def stub_ctx_all_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, object], _RecordingRedis]:
    """3 个 step 全 PASS —— 走 ``RunStatus.PASS`` 的正常路径。"""
    ctx, redis_stub, _ = _build_ctx(monkeypatch, outcomes=["PASS", "PASS", "PASS"])
    return ctx, redis_stub


@pytest.fixture()
def stub_ctx_no_steps(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """一个真实 run，其选择解析出零个 step —— issue-#109 的形态。"""
    ctx, _, _ = _build_ctx(monkeypatch, outcomes=[], steps=[])
    return ctx


@pytest.fixture()
def stub_ctx_empty(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """``RunRepo.get_with_selection`` 返回 ``(None, [])`` —— run 缺失路径。"""
    ctx, _, _ = _build_ctx(
        monkeypatch,
        outcomes=[],
        steps=[],
        run=None,
        use_default_run=False,
    )
    return ctx


@pytest.fixture()
def stub_ctx_auto_self_heal(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, object], _RecordingRedis]:
    """一个 selector 失败被修复，并在 auto 自主度下重试到 PASS。"""
    capability = _make_capability()
    capability.autonomy_level = AutonomyLevel.AUTO
    capability.features_json = {}
    step = _make_step(
        "s0",
        {"tool": "browser_click", "arguments": {"selector": "#old"}},
    )
    step.mcp_provider = "playwright-mcp"
    step.target_kind = TargetKind.FE_WEB
    ctx, redis_stub, _ = _build_ctx(
        monkeypatch,
        outcomes=["FAIL", "PASS"],
        steps=[step],
        capability=capability,
    )

    async def _repair(**kwargs: object) -> object:
        from divine_api.schemas.self_heal import SelectorRepairPublic

        test_step = cast("MagicMock", kwargs["test_step"])
        test_step.code = '{"tool":"browser_click","arguments":{"selector":"#new"}}'
        return SelectorRepairPublic(
            step_id="s0",
            old_selector="#old",
            new_selector="#new",
            updated_code=test_step.code,
            rationale="stable id",
            confidence=0.9,
            code_sha256="a" * 64,
        )

    async def _persist(**_kwargs: object) -> bool:
        return True

    import divine_runner.jobs.run_test_case as job_mod

    monkeypatch.setattr(job_mod, "_try_auto_self_heal", _repair)
    monkeypatch.setattr(job_mod, "_persist_auto_self_heal", _persist)
    return ctx, redis_stub


@pytest.fixture()
def stub_ctx_selector_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, object], _RecordingRedis]:
    """非 auto 下的 selector 失败只做归类，不做变更也不重试。"""
    capability = _make_capability()
    capability.autonomy_level = AutonomyLevel.SEMI_AUTO
    step = _make_step(
        "s0",
        {"tool": "browser_click", "arguments": {"selector": "#submit"}},
    )
    step.target_kind = TargetKind.FE_WEB
    ctx, redis_stub, _ = _build_ctx(
        monkeypatch,
        outcomes=["FAIL"],
        steps=[step],
        capability=capability,
    )
    return ctx, redis_stub


# 测试里复用的再导出
__all__ = [
    "StepOutcome",
    "clean_runner_env",
    "fake_redis",
    "stub_ctx_all_pass",
    "stub_ctx_auto_self_heal",
    "stub_ctx_empty",
    "stub_ctx_selector_fail",
    "stub_ctx_with_run",
]
