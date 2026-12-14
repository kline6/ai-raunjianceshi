"""M1c run orchestrator 的测试。

在 CI 里对着真实 Postgres 单测 orchestrator 很难，所以
``conftest.py`` 里的 fixture 把 orchestrator 实例化的三个 repo
（``RunRepo`` / ``RunStepRepo`` / ``WorkspaceCapabilityRepo``）、
:class:`McpInvoker`、:class:`McpRegistry` 以及 Redis publisher 都换成桩件。

下面四个测试覆盖：

* 带一个失败步骤的完整事件序列，
* 每步的 DB 插入按顺序记录，
* 全 PASS 聚合驱动 ``RunStatus.PASS``，
* run 缺失时返回结构化错误而不是抛异常。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import MagicMock

import pytest
from divine_runner.jobs.run_test_case import run_test_case

pytestmark = pytest.mark.asyncio


async def test_publishes_full_event_sequence_with_one_fail(
    stub_ctx_with_run: tuple[dict[str, object], object],
) -> None:
    """3 个 step（2 PASS + 1 FAIL）→ run.started + 3*(start/completed) + run.completed。"""
    ctx, redis_stub = stub_ctx_with_run
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "FAIL"
    published = redis_stub.published["run:run-1"]  # type: ignore[attr-defined]
    events = [json.loads(m)["event"] for m in published]
    assert events[0] == "run.started"
    assert events[-1] == "run.completed"
    assert events.count("run.step.started") == 3
    assert events.count("run.step.completed") == 3


async def test_persists_three_run_steps(
    stub_ctx_with_run: tuple[dict[str, object], object],
) -> None:
    """选择里每个 step 对应一次 ``RunStepRepo.create_step`` 调用。"""
    ctx, _ = stub_ctx_with_run
    await run_test_case(ctx, "run-1")
    inserted = ctx["_inserted_steps"]
    assert isinstance(inserted, list)
    assert len(inserted) == 3


async def test_all_pass_marks_run_pass(
    stub_ctx_all_pass: tuple[dict[str, object], object],
) -> None:
    """没有失败步骤 → run 报 PASS，passed 计数与总数一致。"""
    ctx, _ = stub_ctx_all_pass
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"
    assert out["passed"] == 3
    assert out["failed"] == 0
    assert out["errored"] == 0


async def test_missing_run_returns_error(stub_ctx_empty: dict[str, object]) -> None:
    """未知 run → 结构化 ``RUN_NOT_FOUND`` 错误，不发任何事件。"""
    out = await run_test_case(stub_ctx_empty, "missing")
    assert out.get("error") == "RUN_NOT_FOUND"


async def test_auto_self_heal_retries_once_and_counts_final_pass(
    stub_ctx_auto_self_heal: tuple[dict[str, object], object],
) -> None:
    ctx, redis_stub = stub_ctx_auto_self_heal
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"
    assert out["passed"] == 1
    inserted = ctx["_inserted_steps"]
    assert isinstance(inserted, list)
    assert len(inserted) == 1
    assert inserted[0]["state_snapshot"] == {
        "failureKind": "selector_changed",
        "action": "step s0",
        "description": "step s0",
        "selfHeal": {
            "failureKind": "selector_changed",
            "oldSelector": "#old",
            "newSelector": "#new",
            "retryCount": 1,
            "originalError": "MCP_TOOL_FAILED: Timeout waiting for locator('#submit')",
            "retryOutcome": "PASS",
            "persisted": True,
        },
    }
    published = redis_stub.published["run:run-1"]  # type: ignore[attr-defined]
    completed = next(
        json.loads(message)["data"]
        for message in published
        if json.loads(message)["event"] == "run.step.completed"
    )
    assert completed["selfHeal"]["retryOutcome"] == "PASS"


async def test_selector_failure_is_classified_without_auto_repair(
    stub_ctx_selector_fail: tuple[dict[str, object], object],
) -> None:
    ctx, _ = stub_ctx_selector_fail
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "FAIL"
    inserted = ctx["_inserted_steps"]
    assert isinstance(inserted, list)
    assert inserted[0]["state_snapshot"] == {
        "failureKind": "selector_changed",
        "action": "step s0",
        "description": "step s0",
    }


async def test_zero_steps_marks_run_error(stub_ctx_no_steps: dict[str, object]) -> None:
    """空选择不得报出一次绿色 run（issue #109）。"""
    out = await run_test_case(stub_ctx_no_steps, "run-1")
    assert out["status"] == "ERROR"
    assert out["total"] == 0


async def test_aborts_subsequent_steps_in_failed_case_and_advances_to_next_case(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """某个 case 的 step 失败后，该 case 后续 step 跳过，接着跑下一个 case。"""
    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_invoker,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    c1_s0 = _make_step("c1_s0", {"tool": "t", "arguments": {}})
    c1_s1 = _make_step("c1_s1", {"tool": "t", "arguments": {}})
    c1_s2 = _make_step("c1_s2", {"tool": "t", "arguments": {}})
    c2_s0 = _make_step("c2_s0", {"tool": "t", "arguments": {}})
    c2_s1 = _make_step("c2_s1", {"tool": "t", "arguments": {}})

    selection = [
        ("case-1", 0, c1_s0),
        ("case-1", 1, c1_s1),
        ("case-1", 2, c1_s2),
        ("case-2", 3, c2_s0),
        ("case-2", 4, c2_s1),
    ]

    invoker = _make_invoker(["PASS", "FAIL", "PASS", "PASS"])
    run = _make_run()
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )
    redis = _RecordingRedis()
    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "redis": redis,
        "invoker": invoker,
        "registry": _make_registry_instance(),
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "FAIL"
    assert out["passed"] == 3  # c1_s0、c2_s0、c2_s1
    assert out["failed"] == 1  # c1_s1
    assert len(inserted_steps) == 4
    case_ids = [s["case_id"] for s in inserted_steps]
    assert case_ids == ["case-1", "case-1", "case-2", "case-2"]


async def test_playwright_config_auto_screenshot_and_highlighting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """playwright_config 里 screenshot='on' 且 highlight_steps=True 触发自动截图。"""
    from divine_mcp.invoker import McpInvoker
    from divine_mcp.models import McpArtifact, McpToolResult

    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    step = _make_step("s0", {"tool": "browser_click", "arguments": {"selector": "#btn-submit"}})
    step.target_kind = "FE_WEB"
    step.mcp_provider = "playwright-mcp"
    selection = [("case-1", 0, step)]

    invocations: list[tuple[str, dict[str, object]]] = []

    class _SpyInvoker(McpInvoker):
        def __init__(self) -> None:
            pass

        async def invoke(
            self,
            *,
            explicit_provider: str | None = None,
            tool: str,
            arguments: dict[str, object],
            ctx: object,
        ) -> McpToolResult:
            invocations.append((tool, arguments))
            if tool == "browser_take_screenshot":
                return McpToolResult(
                    ok=True,
                    artifacts=[
                        McpArtifact(
                            kind="SCREENSHOT",
                            filename="auto-shot.png",
                            content_type="image/png",
                            bytes=b"fake-png-bytes",
                        )
                    ],
                    duration_ms=50,
                )
            return McpToolResult(ok=True, stdout="{}", duration_ms=10)

    run = _make_run()
    run.metadata_json = {
        "playwright_config": {
            "screenshot": "on",
            "highlight_steps": True,
            "headless": True,
        }
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )
    redis = _RecordingRedis()
    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "redis": redis,
        "invoker": _SpyInvoker(),
        "registry": _make_registry_instance(),
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"

    tools_called = [tool for tool, _ in invocations]
    # 在 step 执行前调用了 highlight
    assert "browser_evaluate" in tools_called
    # step 本身被调用
    assert "browser_click" in tools_called
    # step 之后抓了自动截图
    assert "browser_take_screenshot" in tools_called


async def test_playwright_config_headed_mode_registers_headed_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """playwright_config 里 headless=False 时，注册带独立 pool id 的有头 provider 配置。"""
    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_invoker,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    step = _make_step("s0", {"tool": "browser_click", "arguments": {"selector": "#btn"}})
    step.target_kind = "FE_WEB"
    step.mcp_provider = "playwright-mcp"
    selection = [("case-1", 0, step)]

    run = _make_run()
    run.metadata_json = {
        "playwright_config": {
            "headless": False,
            "screenshot": "off",
            "highlight_steps": False,
        }
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )
    redis = _RecordingRedis()
    registry = _make_registry_instance("ws-1")
    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "redis": redis,
        "invoker": _make_invoker(["PASS"]),
        "registry": registry,
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"

    provider = registry._by_workspace["ws-1"]["playwright-mcp"]
    assert provider.id == "builtin:playwright-mcp:ws-1:headed"
    assert "--headless" not in provider.command
    assert provider.config_json["headless"] is False


async def test_playwright_config_bypasses_highlight_when_headless_and_no_media(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """headless=True、screenshot='off'、video='off' 时，highlight_steps 被跳过。"""
    from divine_mcp.invoker import McpInvoker
    from divine_mcp.models import McpToolResult

    from .conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    step = _make_step("s0", {"tool": "browser_click", "arguments": {"selector": "#btn"}})
    step.target_kind = "FE_WEB"
    step.mcp_provider = "playwright-mcp"
    selection = [("case-1", 0, step)]

    run = _make_run()
    run.metadata_json = {
        "playwright_config": {
            "headless": True,
            "screenshot": "off",
            "video": "off",
            "highlight_steps": True,
        }
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )
    redis = _RecordingRedis()
    registry = _make_registry_instance("ws-1")
    tools_called: list[str] = []

    class _CaptureInvoker(McpInvoker):
        def __init__(self) -> None:
            pass

        async def invoke(
            self,
            *,
            explicit_provider: str | None = None,
            tool: str,
            arguments: dict[str, object],
            ctx: object,
        ) -> McpToolResult:
            tools_called.append(tool)
            return McpToolResult(ok=True, stdout="{}", duration_ms=10)

    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "redis": redis,
        "invoker": _CaptureInvoker(),
        "registry": registry,
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"

    # 因为 headless 为 True 且 screenshot / video 都关，highlight 的 evaluate 调用被跳过
    assert "browser_evaluate" not in tools_called


async def test_build_highlight_script_strategies() -> None:
    """_build_highlight_script 正确处理 CSS、XPath、text、id、name、data-testid 与 role 选择器。"""
    from divine_runner.jobs.run_test_case import _build_highlight_script

    css_js = _build_highlight_script("#submit-btn")
    assert '"#submit-btn"' in css_js
    assert "data-divine-highlight" in css_js
    assert "document.querySelector" in css_js

    xpath_js = _build_highlight_script("//button[@id='save']")
    assert "document.evaluate" in xpath_js
    assert "\"//button[@id='save']\"" in xpath_js

    text_js = _build_highlight_script("text='Sign In'")
    assert "createTreeWalker" in text_js
    assert "Sign In" in text_js
    assert "needle" in text_js

    id_js = _build_highlight_script("id=username")
    assert "document.getElementById" in id_js
    assert "username" in id_js

    name_js = _build_highlight_script("name=password")
    assert "sel.startsWith('name=')" in name_js
    assert '"name=password"' in name_js

    testid_js = _build_highlight_script("data-testid=login-btn")
    assert "sel.startsWith('data-testid=')" in testid_js
    assert '"data-testid=login-btn"' in testid_js

    role_js = _build_highlight_script("role=button")
    assert "sel.startsWith('role=')" in role_js
    assert '"role=button"' in role_js


async def test_clean_session_between_cases_recycles_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """clean_session_between_cases 会在不同 case 之间触发 provider 会话回收。"""
    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_invoker,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    recycled_providers: list[str] = []

    class _SpyPool:
        async def recycle_provider(self, provider_id: str) -> None:
            recycled_providers.append(provider_id)

    step1 = _make_step("s1", {"tool": "browser_click", "arguments": {"selector": "#btn1"}})
    step1.target_kind = "FE_WEB"
    step1.mcp_provider = "playwright-mcp"

    step2 = _make_step("s2", {"tool": "browser_click", "arguments": {"selector": "#btn2"}})
    step2.target_kind = "FE_WEB"
    step2.mcp_provider = "playwright-mcp"

    selection = [("case-1", 0, step1), ("case-2", 1, step2)]

    run = _make_run()
    run.metadata_json = {
        "playwright_config": {
            "headless": False,
            "clean_session_between_cases": True,
            "screenshot": "off",
        }
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )
    redis = _RecordingRedis()
    registry = _make_registry_instance("ws-1")
    invoker = _make_invoker(["PASS", "PASS"])
    invoker.pool = _SpyPool()  # type: ignore[assignment]
    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "redis": redis,
        "invoker": invoker,
        "registry": registry,
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"

    # case-1 与 case-2 之间必须回收过，外加最后的清理
    assert len(recycled_providers) >= 2
    assert "builtin:playwright-mcp:ws-1:headed" in recycled_providers


async def test_playwright_video_recording_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """video='on' 会按 case 触发 browser_start_video 与 browser_stop_video。"""
    from divine_mcp.models import McpToolResult

    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_invoker,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    invoked_tools: list[str] = []

    step1 = _make_step("s1", {"tool": "browser_click", "arguments": {"selector": "#btn1"}})
    step1.target_kind = "FE_WEB"
    step1.mcp_provider = "builtin:playwright-mcp:ws-1"

    step2 = _make_step("s2", {"tool": "browser_click", "arguments": {"selector": "#btn2"}})
    step2.target_kind = "FE_WEB"
    step2.mcp_provider = "builtin:playwright-mcp:ws-1"

    selection = [("case-1", 0, step1), ("case-2", 1, step2)]

    run = _make_run()
    run.metadata_json = {
        "playwright_config": {
            "headless": True,
            "video": "on",
            "screenshot": "off",
        }
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )
    redis = _RecordingRedis()
    registry = _make_registry_instance("ws-1")
    invoker = _make_invoker(["PASS", "PASS"])
    orig_invoke = invoker.invoke

    async def _tracking_invoke(*, tool: str, **kwargs: object) -> McpToolResult:
        invoked_tools.append(tool)
        if tool == "browser_stop_video":
            return McpToolResult(
                ok=True,
                output={},
                stdout="### Result\n- [Video](.playwright-mcp/video-mock.webm)",
                duration_ms=5,
            )
        return await orig_invoke(tool=tool, **kwargs)

    invoker.invoke = _tracking_invoke  # type: ignore[assignment]
    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "redis": redis,
        "invoker": invoker,
        "registry": registry,
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"

    # 必须为 case-1 和 case-2 启停录像
    assert invoked_tools.count("browser_start_video") == 2
    assert invoked_tools.count("browser_stop_video") == 2


async def test_playwright_config_highlight_steps_camel_case_and_failure_screenshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """highlightSteps（camelCase）与失败截图在 target_pw_provider 下正常工作。"""
    from divine_mcp.errors import McpToolFailed
    from divine_mcp.invoker import McpInvoker
    from divine_mcp.models import McpArtifact, McpToolResult

    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    step = _make_step("s0", {"tool": "browser_click", "arguments": {"selector": "#missing"}})
    step.target_kind = "FE_WEB"
    step.mcp_provider = "playwright-mcp"
    selection = [("case-1", 0, step)]

    invocations: list[tuple[str | None, str, dict[str, object]]] = []

    class _SpyInvoker(McpInvoker):
        def __init__(self) -> None:
            pass

        async def invoke(
            self,
            *,
            explicit_provider: str | None = None,
            tool: str,
            arguments: dict[str, object],
            ctx: object,
        ) -> McpToolResult:
            invocations.append((explicit_provider, tool, arguments))
            if tool == "browser_click":
                raise McpToolFailed("Timeout waiting for locator('#missing')")
            if tool == "browser_take_screenshot":
                return McpToolResult(
                    ok=True,
                    artifacts=[
                        McpArtifact(
                            kind="SCREENSHOT",
                            filename="fail-shot.png",
                            content_type="image/png",
                            bytes=b"fake-fail-bytes",
                        )
                    ],
                    duration_ms=50,
                )
            return McpToolResult(ok=True, stdout="{}", duration_ms=10)

    run = _make_run()
    run.metadata_json = {
        "playwright_config": {
            "screenshot": "only-on-failure",
            "highlightSteps": True,  # 来自前端的 camelCase
            "headless": True,
        }
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )
    redis = _RecordingRedis()
    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "redis": redis,
        "invoker": _SpyInvoker(),
        "registry": _make_registry_instance(),
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "FAIL"

    tools = [(prov, tool) for prov, tool, _ in invocations]
    # 在 target_pw_provider 上调用了 highlight
    target_prov = "builtin:playwright-mcp:ws-1"
    assert (target_prov, "browser_evaluate") in tools
    # step 被调用
    assert ("playwright-mcp", "browser_click") in tools
    # 失败截图用的是 target_pw_provider
    assert (target_prov, "browser_take_screenshot") in tools


async def test_build_highlight_script_includes_scroll_and_dual_layer() -> None:
    from divine_runner.jobs.run_test_case import _build_highlight_script

    script = _build_highlight_script("#submit-btn")
    assert "scrollIntoView" in script
    assert "data-divine-highlight" in script
    assert "2563eb" in script


async def test_highlight_steps_executes_action_captures_after_shot_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """完整生命周期：动作前高亮、执行动作、动作后截图、清除高亮。"""
    from divine_mcp.invoker import McpInvoker
    from divine_mcp.models import McpArtifact, McpToolResult

    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    step = _make_step("s0", {"tool": "browser_click", "arguments": {"selector": "#submit-btn"}})
    step.target_kind = "FE_WEB"
    step.mcp_provider = "playwright-mcp"
    selection = [("case-1", 0, step)]

    invocations: list[tuple[str | None, str, dict[str, object]]] = []

    class _SpyInvoker(McpInvoker):
        def __init__(self) -> None:
            pass

        async def invoke(
            self,
            *,
            explicit_provider: str | None = None,
            tool: str,
            arguments: dict[str, object],
            ctx: object,
        ) -> McpToolResult:
            invocations.append((explicit_provider, tool, arguments))
            if tool == "browser_take_screenshot":
                return McpToolResult(
                    ok=True,
                    artifacts=[
                        McpArtifact(
                            kind="SCREENSHOT",
                            filename="step-shot.png",
                            content_type="image/png",
                            bytes=b"fake-bytes",
                        )
                    ],
                    duration_ms=40,
                )
            return McpToolResult(ok=True, stdout="{}", duration_ms=10)

    run = _make_run()
    run.metadata_json = {
        "playwright_config": {
            "screenshot": "on",
            "highlightSteps": True,
            "headless": True,
        }
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )
    redis = _RecordingRedis()
    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "redis": redis,
        "invoker": _SpyInvoker(),
        "registry": _make_registry_instance(),
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"

    tools = [tool for _, tool, _ in invocations]
    # 双截图的调用序列：
    # 1. browser_evaluate（预清除上一轮的幽灵高亮）
    # 2. browser_evaluate（高亮目标元素）
    # 3. browser_take_screenshot（带高亮的动作前截图）
    # 4. browser_click（步骤动作）
    # 5. browser_evaluate（动作后重新高亮）
    # 6. browser_take_screenshot（动作后截图）
    # 7. browser_evaluate（finally 里清除高亮）
    assert tools == [
        "browser_evaluate",
        "browser_evaluate",
        "browser_take_screenshot",
        "browser_click",
        "browser_evaluate",
        "browser_take_screenshot",
        "browser_evaluate",
    ]
    # 检查预清除确实去掉了之前的高亮
    pre_clear_script = str(invocations[0][2].get("script", ""))
    assert "removeAttribute('data-divine-highlight')" in pre_clear_script

    # 检查高亮脚本设置了高亮并滚动了
    highlight_script = str(invocations[1][2].get("script", ""))
    assert "data-divine-highlight" in highlight_script
    assert "scrollIntoView" in highlight_script

    # 检查动作后重新高亮设置了高亮
    rehighlight_script = str(invocations[4][2].get("script", ""))
    assert "data-divine-highlight" in rehighlight_script

    # 检查最后一次 evaluate 清掉了它
    final_clear_script = str(invocations[6][2].get("script", ""))
    assert "removeAttribute('data-divine-highlight')" in final_clear_script


async def test_dual_screenshot_captures_pre_and_post_with_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """双截图：抓动作前（带高亮元数据）与动作后两张。"""
    from divine_mcp.invoker import McpInvoker
    from divine_mcp.models import McpArtifact, McpToolResult

    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    step = _make_step("s0", {"tool": "browser_click", "arguments": {"selector": "#login-button"}})
    step.target_kind = "FE_WEB"
    step.mcp_provider = "playwright-mcp"
    selection = [("case-1", 0, step)]

    class _SpyInvoker(McpInvoker):
        def __init__(self) -> None:
            pass

        async def invoke(
            self,
            *,
            explicit_provider: str | None = None,
            tool: str,
            arguments: dict[str, object],
            ctx: object,
        ) -> McpToolResult:
            if tool == "browser_take_screenshot":
                return McpToolResult(
                    ok=True,
                    artifacts=[
                        McpArtifact(
                            kind="SCREENSHOT",
                            filename="screenshot-1.png",
                            content_type="image/png",
                            bytes=b"fake-bytes",
                        )
                    ],
                    duration_ms=40,
                )
            return McpToolResult(ok=True, stdout="{}", duration_ms=10)

    run = _make_run()
    run.metadata_json = {
        "playwright_config": {
            "screenshot": "on",
            "highlightSteps": True,
            "headless": True,
        }
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )

    uploaded_artifacts_capture: list[list[McpArtifact]] = []

    async def _mock_upload_artifacts(*args: object, **kwargs: object) -> None:
        artifacts = kwargs.get("artifacts")
        if artifacts:
            uploaded_artifacts_capture.append(list(artifacts))  # type: ignore[arg-type]

    monkeypatch.setattr("divine_runner.artifacts.upload_artifacts", _mock_upload_artifacts)

    redis = _RecordingRedis()
    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "redis": redis,
        "invoker": _SpyInvoker(),
        "registry": _make_registry_instance(),
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"

    assert len(uploaded_artifacts_capture) == 1
    arts = uploaded_artifacts_capture[0]
    assert len(arts) == 2

    # 动作前截图
    assert arts[0].filename == "screenshot-before.png"
    assert arts[0].metadata == {
        "phase": "before",
        "highlight": True,
        "selector": "#login-button",
    }

    # 动作后截图
    assert arts[1].filename == "screenshot-after.png"
    assert arts[1].metadata == {"phase": "after"}


async def test_finalize_run_updates_skipped_for_zero_step_planned_cases(
    stub_ctx_all_pass: tuple[dict[str, object], object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """planned_cases 里出现 0 步的 case 时，它被更新为 SKIP。"""
    import divine_runner.jobs.run_test_case as job_mod

    ctx, _ = stub_ctx_all_pass
    factory = ctx["session_factory"]
    executed_statements: list[object] = []
    original_factory = factory

    orig_repo_cls = job_mod.RunRepo

    class _PatchedRunRepo(orig_repo_cls):  # type: ignore[misc,valid-type]
        async def get_by_id(self, _run_id: str) -> MagicMock | None:
            r = await super().get_by_id(_run_id)
            if r is not None:
                r.metadata_json = {
                    "planned_cases": [
                        {"case_id": "case-1", "total_steps": 3},
                        {"case_id": "c2-empty", "total_steps": 0},
                    ]
                }
            return r

    monkeypatch.setattr(job_mod, "RunRepo", _PatchedRunRepo)

    @asynccontextmanager
    async def _inspecting_factory() -> AsyncIterator[Any]:
        async with original_factory() as session:
            orig_exec = session.execute

            async def _exec(stmt: object) -> Any:
                executed_statements.append(stmt)
                return await orig_exec(stmt)

            session.execute = _exec
            yield session

    ctx["session_factory"] = _inspecting_factory
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "PASS"

    update_stmts = [s for s in executed_statements if "UPDATE test_cases" in str(s)]
    assert len(update_stmts) == 2
    # 校验第二条语句把 last_run_result 改成了 SKIP
    second_stmt = update_stmts[1]
    vals = getattr(second_stmt, "_values", {})
    val_map = {getattr(k, "key", str(k)): v for k, v in vals.items()}
    assert getattr(val_map.get("last_run_result"), "value", None) == "SKIP"
    assert getattr(val_map.get("last_run_id"), "value", None) == "run-1"
    assert getattr(val_map.get("last_duration_ms"), "value", None) == 0


async def test_complex_mixed_run_all_case_conditions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """混合运行测试：一个通过的 case、一个 0 步 case、一个空步 case、一个失败 case。"""

    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_invoker,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    # 1. Case Pass：2 个 step，都 PASS
    c1_s0 = _make_step("c1_s0", {"tool": "t", "arguments": {}})
    c1_s1 = _make_step("c1_s1", {"tool": "t", "arguments": {}})

    # 2. Case Blank：第 0 步为空（action="   "、code=None），第 1 步正常 PASS
    c3_s0 = _make_step("c3_s0", None)
    c3_s0.action = "   "
    c3_s0.code = None
    c3_s1 = _make_step("c3_s1", {"tool": "t", "arguments": {}})

    # 3. Case Fail：第 0 步 FAIL，第 1 步中止
    c4_s0 = _make_step("c4_s0", {"tool": "t", "arguments": {}})
    c4_s1 = _make_step("c4_s1", {"tool": "t", "arguments": {}})

    selection = [
        ("case-pass", 0, c1_s0),
        ("case-pass", 1, c1_s1),
        ("case-blank", 2, c3_s0),
        ("case-blank", 3, c3_s1),
        ("case-fail", 4, c4_s0),
        ("case-fail", 5, c4_s1),
    ]

    # 调用序列：c1_s0（PASS）、c1_s1（PASS）、c3_s0 为空故跳过（不调用）、c3_s1（PASS）、c4_s0（FAIL）
    invoker = _make_invoker(["PASS", "PASS", "PASS", "FAIL"])
    run = _make_run()
    run.metadata_json = {
        "planned_cases": [
            {"case_id": "case-pass", "total_steps": 2},
            {"case_id": "case-empty", "total_steps": 0},
            {"case_id": "case-blank", "total_steps": 2},
            {"case_id": "case-fail", "total_steps": 2},
        ]
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )

    executed_statements: list[object] = []
    original_factory = _session_factory(_make_project())

    @asynccontextmanager
    async def _inspecting_factory() -> AsyncIterator[Any]:
        async with original_factory() as session:
            orig_exec = session.execute

            async def _exec(stmt: object) -> Any:
                executed_statements.append(stmt)
                return await orig_exec(stmt)

            session.execute = _exec
            yield session

    ctx: dict[str, object] = {
        "session_factory": _inspecting_factory,
        "redis": _RecordingRedis(),
        "invoker": invoker,
        "registry": _make_registry_instance(),
    }
    out = await run_test_case(ctx, "run-1")

    # run 级结果
    assert out["status"] == "FAIL"
    assert out["passed"] == 3  # c1_s0、c1_s1、c3_s1
    assert out["failed"] == 1  # c4_s0
    assert out["skipped"] == 1  # c3_s0

    # 共执行/记录 5 个 step：c1_s0、c1_s1、c3_s0、c3_s1、c4_s0（c4_s1 因 fail-fast 中止）
    assert len(inserted_steps) == 5
    assert inserted_steps[2]["outcome"] == "SKIP"
    assert "EMPTY_STEP: step action is blank" in str(inserted_steps[2].get("error_message"))

    # test_cases 的数据库更新：
    update_stmts = [s for s in executed_statements if "UPDATE test_cases" in str(s)]
    assert len(update_stmts) == 2

    # 校验 executed cases 那条语句
    first_stmt = update_stmts[0]
    first_vals = getattr(first_stmt, "_values", {})
    first_val_map = {getattr(k, "key", str(k)): v for k, v in first_vals.items()}
    # case-pass 与 case-blank 必须以 PASS 收尾，case-fail 以 FAIL 收尾
    res_case = getattr(first_val_map.get("last_run_result"), "whens", [])
    assert len(res_case) == 3
    # 第二条语句把 case-empty 更新为 SKIP
    second_stmt = update_stmts[1]
    second_vals = getattr(second_stmt, "_values", {})
    val_map = {getattr(k, "key", str(k)): v for k, v in second_vals.items()}
    assert getattr(val_map.get("last_run_result"), "value", None) == "SKIP"
    assert getattr(val_map.get("last_run_id"), "value", None) == "run-1"
    assert getattr(val_map.get("last_duration_ms"), "value", None) == 0


@pytest.mark.asyncio
async def test_pre_artifacts_preserved_on_step_failure_without_validation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """某步骤失败且带 highlight pre_artifacts 时，不得抛 McpToolResult 校验错误。"""
    from divine_mcp.errors import McpToolFailed
    from divine_mcp.invoker import McpInvoker
    from divine_mcp.models import McpArtifact, McpToolResult

    from tests.conftest import (
        _install_repo_stubs,
        _make_capability,
        _make_project,
        _make_registry_instance,
        _make_run,
        _make_step,
        _RecordingRedis,
        _session_factory,
    )

    step = _make_step(
        "s0",
        {"tool": "browser_click", "arguments": {"selector": "span.text-shield-cyan.underline"}},
    )
    step.target_kind = "FE_WEB"
    step.mcp_provider = "playwright-mcp"
    selection = [("case-1", 0, step)]

    class _FailingInvoker(McpInvoker):
        def __init__(self) -> None:
            pass

        async def invoke(
            self,
            *,
            explicit_provider: str | None = None,
            tool: str,
            arguments: dict[str, object],
            ctx: object,
        ) -> McpToolResult:
            if tool == "browser_take_screenshot":
                return McpToolResult(
                    ok=True,
                    artifacts=[
                        McpArtifact(
                            kind="SCREENSHOT",
                            filename="pre-shot.png",
                            content_type="image/png",
                            bytes=b"pre-bytes",
                        )
                    ],
                    duration_ms=25,
                )
            if tool == "browser_click":
                raise McpToolFailed("Element not found: span.text-shield-cyan.underline")
            return McpToolResult(ok=True, stdout="{}", duration_ms=10)

    run = _make_run()
    run.metadata_json = {
        "playwright_config": {
            "screenshot": "on",
            "highlightSteps": True,
            "headless": True,
        }
    }
    cap = _make_capability()
    inserted_steps: list[dict[str, object]] = []
    _install_repo_stubs(
        monkeypatch,
        run=run,
        selection=selection,
        capability=cap,
        inserted_steps=inserted_steps,
    )

    uploaded_artifacts: list[list[McpArtifact]] = []

    async def _mock_upload(*args: object, **kwargs: object) -> None:
        artifacts = kwargs.get("artifacts")
        if artifacts:
            uploaded_artifacts.append(list(artifacts))  # type: ignore[arg-type]

    monkeypatch.setattr("divine_runner.artifacts.upload_artifacts", _mock_upload)

    ctx: dict[str, object] = {
        "session_factory": _session_factory(_make_project()),
        "invoker": _FailingInvoker(),
        "redis": _RecordingRedis(),
        "registry": _make_registry_instance(),
    }
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "FAIL"
    assert len(inserted_steps) == 1
    assert inserted_steps[0]["outcome"] == "FAIL"
    assert len(uploaded_artifacts) >= 1
    assert any(a.filename == "screenshot-before.png" for sub in uploaded_artifacts for a in sub)
