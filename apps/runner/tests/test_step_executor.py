""":func:`divine_runner.executors.step_executor.execute_step` 的测试。

我们整体 mock 掉 :class:`divine_mcp.invoker.McpInvoker` —— 执行器的
职责只是解析信封、分派、映射结果，所以测试面就是那棵四叉
决策树：

* 无 code 且无翻译器（LLM 未就绪）→ ERROR，带 ``LLM_NOT_READY``；
* 格式正确的 code + 正常 invoker → PASS；
* invoker 抛 :class:`McpToolFailed` → FAIL；
* code 无法解析 → ERROR。

每个测试同时断言结果与诊断用的 ``error_message``，于是改动
对外暴露的原因字符串会立刻失败，而不是悄悄劣化
run 记录。
"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from divine_mcp.errors import McpToolFailed
from divine_mcp.models import McpToolResult
from divine_runner.executors.step_executor import _extract_b64_screenshot, execute_step
from divine_shared.domain.enums import StepOutcome, TargetKind

pytestmark = pytest.mark.asyncio


def _step(
    code: str | None,
    provider: str = "api-http-mcp",
    target: TargetKind = TargetKind.BE_REST,
) -> MagicMock:
    """构造一个满足执行器需要的 TestStep ORM 行替身。

    执行器只读 ``id`` / ``code`` / ``mcp_provider`` / ``target_kind``，
    所以带这些属性的 :class:`MagicMock` 就够了 —— 我们故意不实例化
    ORM 模型，让测试不沾 DB 管线。
    """
    step = MagicMock()
    step.id = "s1"
    step.code = code
    step.mcp_provider = provider
    step.target_kind = target.value
    return step


async def test_no_code_without_translator_fails_llm_not_ready() -> None:
    inv = MagicMock()
    inv.invoke = AsyncMock()
    result = await execute_step(
        invoker=inv,
        test_step=_step(None),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.ERROR
    assert result.error_message is not None
    assert result.error_message.startswith("LLM_NOT_READY")
    inv.invoke.assert_not_awaited()


async def test_with_code_passes() -> None:
    """正常路径：invoker 返回 ok → 步骤结果为 PASS，stdout 透传。"""
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="{}", duration_ms=42)
    )
    code = json.dumps({"tool": "http.request", "arguments": {"method": "GET", "url": "x"}})
    result = await execute_step(
        invoker=inv,
        test_step=_step(code),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    assert result.stdout == "{}"
    assert result.mcp_result is not None
    inv.invoke.assert_awaited_once()


async def test_failed_assertion_marks_fail() -> None:
    """invoker 抛 :class:`McpToolFailed` → 步骤结果升为 FAIL。"""
    inv = MagicMock()
    inv.invoke = AsyncMock(side_effect=McpToolFailed("status 200 != 404"))
    code = json.dumps({"tool": "http.request", "arguments": {}})
    result = await execute_step(
        invoker=inv,
        test_step=_step(code),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.FAIL
    assert result.error_message is not None
    assert "MCP_TOOL_FAILED" in result.error_message


async def test_invalid_json_marks_error() -> None:
    """垃圾 ``code`` 直接短路成 ERROR，带 ``INVALID_STEP_CODE``。"""
    inv = MagicMock()
    inv.invoke = AsyncMock()
    result = await execute_step(
        invoker=inv,
        test_step=_step("not json"),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.ERROR
    assert result.error_message is not None
    assert "INVALID_STEP_CODE" in result.error_message
    inv.invoke.assert_not_awaited()


async def test_legacy_browser_tools_are_normalized() -> None:
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=42)
    )
    code = json.dumps({"tool": "browser.navigate", "arguments": {"url": "https://example.com"}})
    result = await execute_step(
        invoker=inv,
        test_step=_step(code, provider="playwright-mcp", target=TargetKind.FE_WEB),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    assert inv.invoke.await_args.kwargs["tool"] == "browser_navigate"


async def test_legacy_browser_assert_text_uses_snapshot() -> None:
    inv = MagicMock()
    inv.invoke = AsyncMock(
        side_effect=[
            McpToolResult(ok=True, output={}, stdout="page loaded", duration_ms=42),
            McpToolResult(ok=True, output={}, stdout="Hello Divine", duration_ms=42),
        ]
    )
    code = json.dumps(
        {
            "tool": "browser.navigate",
            "arguments": {"url": "https://example.com"},
            "assertions": [
                {"tool": "browser.assert_text", "arguments": {"contains": "Hello Divine"}}
            ],
        }
    )
    result = await execute_step(
        invoker=inv,
        test_step=_step(code, provider="playwright-mcp", target=TargetKind.FE_WEB),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    assert inv.invoke.await_args_list[1].kwargs["tool"] == "browser_snapshot"


# ---------------------------------------------------------------------------
# M3-10 —— 执行期的 agentic action→code 翻译
# ---------------------------------------------------------------------------


def _agentic_step(provider: str = "playwright-mcp") -> MagicMock:
    step = _step(None, provider=provider, target=TargetKind.FE_WEB)
    step.action = "click the Buy button"
    return step


async def test_agentic_step_without_translator_fails_llm_not_ready() -> None:
    """排队之后就绪状态消失 → ERROR LLM_NOT_READY，不发起 MCP 调用。"""
    inv = MagicMock()
    inv.invoke = AsyncMock()
    result = await execute_step(
        invoker=inv,
        test_step=_agentic_step(),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        translator=None,
    )
    assert result.outcome == StepOutcome.ERROR
    assert result.error_message is not None
    assert result.error_message.startswith("LLM_NOT_READY")
    inv.invoke.assert_not_awaited()


async def test_translator_translates_then_invokes() -> None:
    """翻译器返回工具信封 → 执行器调用它 → PASS。"""
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="clicked", duration_ms=10)
    )

    async def translator(action: str) -> dict[str, object]:
        assert action == "click the Buy button"
        return {"tool": "browser_click", "arguments": {"selector": "#buy"}}

    result = await execute_step(
        invoker=inv,
        test_step=_agentic_step(),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        translator=translator,
    )
    assert result.outcome == StepOutcome.PASS
    assert inv.invoke.await_args.kwargs["tool"] == "browser_click"
    assert inv.invoke.await_args.kwargs["arguments"] == {"selector": "#buy"}


async def test_translator_returns_none_skips() -> None:
    """无法翻译的 action → SKIP 并带 AGENTIC_TRANSLATE_FAILED，不调用。"""
    inv = MagicMock()
    inv.invoke = AsyncMock()

    async def translator(_action: str) -> None:
        return None

    result = await execute_step(
        invoker=inv,
        test_step=_agentic_step(),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        translator=translator,
    )
    assert result.outcome == StepOutcome.SKIP
    assert result.error_message is not None
    assert "AGENTIC_TRANSLATE_FAILED" in result.error_message
    inv.invoke.assert_not_awaited()


async def test_translator_raises_errors() -> None:
    """翻译器异常被收住 → ERROR，run 继续跑。"""
    inv = MagicMock()
    inv.invoke = AsyncMock()

    async def translator(_action: str) -> dict[str, object]:
        raise RuntimeError("provider down")

    result = await execute_step(
        invoker=inv,
        test_step=_agentic_step(),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        translator=translator,
    )
    assert result.outcome == StepOutcome.ERROR
    assert result.error_message is not None
    assert "AGENTIC_TRANSLATE_ERROR" in result.error_message


async def test_classify_mcp_error_browser_lock() -> None:
    """浏览器锁错误升为 StepOutcome.ERROR，并标记 is_fatal_infra。"""
    from divine_runner.executors.step_executor import classify_mcp_error

    raw = (
        "### Error\n"
        "Error: Browser is already in use for /Users/test/Library/Caches/ms-playwright-mcp/chrome, "
        "use --isolated to run multiple instances of the same browser"
    )
    outcome, clean_msg, is_fatal = classify_mcp_error(raw)
    assert outcome == StepOutcome.ERROR
    assert is_fatal is True
    assert "MCP_TOOL_ERROR: Browser is already in use" in clean_msg
    assert "###" not in clean_msg


async def test_classify_mcp_error_assertion_failure() -> None:
    """普通元素失败保持 StepOutcome.FAIL，is_fatal_infra 为 False。"""
    from divine_runner.executors.step_executor import classify_mcp_error

    raw = 'Error: "#submit-btn" does not match any elements.'
    outcome, clean_msg, is_fatal = classify_mcp_error(raw)
    assert outcome == StepOutcome.FAIL
    assert is_fatal is False
    assert clean_msg == 'MCP_TOOL_FAILED: "#submit-btn" does not match any elements.'


async def test_browser_lock_step_execution_marks_error_and_fatal_infra() -> None:
    """浏览器锁错误下 execute_step 返回 StepOutcome.ERROR 且 is_fatal_infra=True。"""
    inv = MagicMock()
    lock_err = (
        "### Error\n"
        "Error: Browser is already in use for /Users/rohmnsa/Library/Caches/ms-playwright-mcp/mcp-chrome, "
        "use --isolated to run multiple instances of the same browser"
    )
    inv.invoke = AsyncMock(side_effect=McpToolFailed(lock_err))
    code = json.dumps({"tool": "browser_navigate", "arguments": {"url": "https://example.com"}})
    result = await execute_step(
        invoker=inv,
        test_step=_step(code, provider="playwright-mcp", target=TargetKind.FE_WEB),
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.ERROR
    assert result.is_fatal_infra is True
    assert result.error_message is not None
    assert "MCP_TOOL_ERROR: Browser is already in use" in result.error_message


@pytest.mark.asyncio
async def test_execute_step_blank_action_skips_without_translator() -> None:
    inv = MagicMock()
    translator = AsyncMock()
    step = SimpleNamespace(
        id="step-blank",
        case_id="tc-blank",
        step_order=1,
        action="   ",
        code=None,
        step_type="agentic",
        expected=None,
        notes=None,
        tags=[],
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,  # type: ignore[arg-type]
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        translator=translator,
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.SKIP
    assert result.error_message == "EMPTY_STEP: step action is blank"
    translator.assert_not_called()
    inv.invoke.assert_not_called()


@pytest.mark.asyncio
async def test_execute_step_resolves_password_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DIVINE_PASSWORD", "super-secret-pw")
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=10)
    )
    step = _step(
        json.dumps(
            {
                "tool": "browser_type",
                "arguments": {"target": "input#pass", "text": "{{password}}"},
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    step.data = {"masked": True}
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["arguments"]["text"] == "super-secret-pw"


@pytest.mark.asyncio
async def test_execute_step_unresolved_password_fails_fast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DIVINE_PASSWORD", raising=False)
    monkeypatch.delenv("TEST_PASSWORD", raising=False)
    monkeypatch.delenv("DIVINE_TEST_PASSWORD", raising=False)
    monkeypatch.delenv("SECRET_PASSWORD", raising=False)
    monkeypatch.delenv("PASSWORD", raising=False)
    inv = MagicMock()
    inv.invoke = AsyncMock()
    step = _step(
        json.dumps(
            {
                "tool": "browser_type",
                "arguments": {"target": "input#pass", "text": "{{password}}"},
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.FAIL
    assert "DIVINE_PASSWORD" in (result.error_message or "")
    inv.invoke.assert_not_called()


@pytest.mark.asyncio
async def test_execute_step_decodes_base64_env_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # base64 里的 "secret_sauce" 就是 "c2VjcmV0X3NhdWNl"
    monkeypatch.setenv("DIVINE_PASSWORD", "base64:c2VjcmV0X3NhdWNl")
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=10)
    )
    step = _step(
        json.dumps(
            {
                "tool": "browser_type",
                "arguments": {"target": "input#pass", "text": "{{password}}"},
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["arguments"]["text"] == "secret_sauce"


@pytest.mark.asyncio
async def test_execute_step_decodes_step_data_encoded_value_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DIVINE_PASSWORD", raising=False)
    monkeypatch.delenv("TEST_PASSWORD", raising=False)
    monkeypatch.delenv("DIVINE_TEST_PASSWORD", raising=False)
    monkeypatch.delenv("SECRET_PASSWORD", raising=False)
    monkeypatch.delenv("PASSWORD", raising=False)
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=10)
    )
    step = _step(
        json.dumps(
            {
                "tool": "browser_type",
                "arguments": {"target": "input#pass", "text": "{{password}}"},
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    # 步骤元数据里存下的 encoded_value：base64("my-vault-secret") -> "bXktdmF1bHQtc2VjcmV0"
    step.data = {"masked": True, "encoded_value": "bXktdmF1bHQtc2VjcmV0"}
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["arguments"]["text"] == "my-vault-secret"


@pytest.mark.asyncio
async def test_execute_step_upload_file_translates_to_run_code_unsafe(
    tmp_path: pytest.TempPathFactory,
) -> None:
    test_file = tmp_path / "test.png"  # type: ignore[operator]
    test_file.write_text("dummy")
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=15)
    )
    step = _step(
        json.dumps(
            {
                "tool": "browser_upload_file",
                "arguments": {"target": "input[type=file]", "file": str(test_file)},
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["tool"] == "browser_run_code_unsafe"
    code = call_kwargs["arguments"]["code"]
    assert f"targetEl.setInputFiles({json.dumps(str(test_file))})" in code
    assert code.count(".first()") == 3
    assert ".first." not in code


@pytest.mark.asyncio
async def test_execute_step_legacy_browser_type_upload_compat(
    tmp_path: pytest.TempPathFactory,
) -> None:
    test_file = tmp_path / "test.png"  # type: ignore[operator]
    test_file.write_text("dummy")
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=15)
    )
    # 旧版录制步骤：工具是 browser_type，带 file 与 files，没有 text
    step = _step(
        json.dumps(
            {
                "tool": "browser_type",
                "arguments": {
                    "target": '[data-testid="file-input"]',
                    "file": str(test_file),
                    "files": [str(test_file)],
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["tool"] == "browser_run_code_unsafe"
    assert "setInputFiles" in call_kwargs["arguments"]["code"]


@pytest.mark.asyncio
async def test_execute_step_skips_fakepath_typing() -> None:
    inv = MagicMock()
    inv.invoke = AsyncMock()
    step = _step(
        json.dumps(
            {
                "tool": "browser_type",
                "arguments": {
                    "target": '[data-testid="file-input"]',
                    "text": "C:\\fakepath\\sample.png",
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    # invoker 根本不该被调用，因为 fakepath 的输入被干净地跳过了
    inv.invoke.assert_not_awaited()
    assert "fakepath" in (result.stdout or "").lower()


@pytest.mark.asyncio
async def test_execute_step_multi_file_upload(
    tmp_path: pytest.TempPathFactory,
) -> None:
    f1 = tmp_path / "doc1.pdf"  # type: ignore[operator]
    f2 = tmp_path / "doc2.pdf"  # type: ignore[operator]
    f1.write_text("file 1")
    f2.write_text("file 2")
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=20)
    )
    step = _step(
        json.dumps(
            {
                "tool": "browser_upload_file",
                "arguments": {
                    "target": "input[type=file]",
                    "files": [str(f1), str(f2)],
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["tool"] == "browser_run_code_unsafe"
    code = call_kwargs["arguments"]["code"]
    files = json.dumps([str(f1), str(f2)])
    assert f"targetEl.setInputFiles({files})" in code
    assert f"nestedInput.setInputFiles({files})" in code
    assert f"fileChooser.setFiles({files})" in code
    assert f"anyFileInput.setInputFiles({files})" in code


async def test_execute_step_with_frame_selector_click() -> None:
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=20)
    )
    step = _step(
        json.dumps(
            {
                "tool": "browser_click",
                "arguments": {
                    "target": "button#submit",
                    "frame_selector": "iframe#login-frame",
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["tool"] == "browser_run_code_unsafe"
    code = call_kwargs["arguments"]["code"]
    assert 'frameLocator("iframe#login-frame")' in code
    assert 'locator("button#submit").click()' in code


async def test_execute_step_with_browser_select_option_sanitizes_args() -> None:
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=20)
    )
    step = _step(
        json.dumps(
            {
                "tool": "browser_select_option",
                "arguments": {
                    "target": "select#country",
                    "selector": "select#country",
                    "values": ["CN"],
                    "value": "CN",
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["tool"] == "browser_select_option"
    assert call_kwargs["arguments"] == {"target": "select#country", "values": ["CN"]}


async def test_execute_step_with_frame_selector_assert() -> None:
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=25)
    )
    step = _step(
        json.dumps(
            {
                "tool": "browser_evaluate",
                "arguments": {
                    "selector": "#success-msg",
                    "text": "Payment complete",
                    "frame_selector": "iframe#checkout-frame",
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["tool"] == "browser_run_code_unsafe"
    code = call_kwargs["arguments"]["code"]
    assert 'frameLocator("iframe#checkout-frame")' in code
    assert 'locator("#success-msg")' in code
    assert "Payment complete" in code


async def test_execute_step_with_nested_chained_frame_selector() -> None:
    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={}, stdout="ok", duration_ms=25)
    )
    step = _step(
        json.dumps(
            {
                "tool": "browser_evaluate",
                "arguments": {
                    "selector": "button#nested-submit",
                    "text": "Submit Nested",
                    "frame_selector": "iframe#outer-frame >>> iframe#inner-frame",
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
    )
    assert result.outcome == StepOutcome.PASS
    inv.invoke.assert_awaited_once()
    call_kwargs = inv.invoke.call_args.kwargs
    assert call_kwargs["tool"] == "browser_run_code_unsafe"
    code = call_kwargs["arguments"]["code"]
    assert 'page.frameLocator("iframe#outer-frame").frameLocator("iframe#inner-frame")' in code
    assert 'locator("button#nested-submit")' in code
    assert "Submit Nested" in code


@pytest.mark.asyncio
async def test_execute_step_solve_captcha_success() -> None:
    test_image_bytes = b"fake-png-data"
    b64_image = base64.b64encode(test_image_bytes).decode("ascii")

    inv = MagicMock()

    async def _invoke(
        *, tool: str, arguments: dict[str, object], **kwargs: object
    ) -> McpToolResult:
        if tool == "browser_run_code_unsafe":
            return McpToolResult(ok=True, output={"result": b64_image}, stdout="", duration_ms=20)
        if tool == "browser_type":
            return McpToolResult(ok=True, output={}, stdout="Typed text", duration_ms=10)
        return McpToolResult(ok=True, output={}, stdout="", duration_ms=5)

    inv.invoke = AsyncMock(side_effect=_invoke)
    mock_solver = AsyncMock(return_value="PRINGSEWU")

    step = _step(
        json.dumps(
            {
                "tool": "browser_solve_captcha",
                "arguments": {
                    "image_selector": "img#captcha-img",
                    "input_selector": "input#captcha-input",
                    "force_uppercase": True,
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        captcha_solver=mock_solver,
    )
    assert result.outcome == StepOutcome.PASS
    assert mock_solver.await_count == 1
    mock_solver.assert_awaited_with(test_image_bytes, True)
    assert inv.invoke.await_count == 2
    # 校验 snapshot 调用
    snap_call = inv.invoke.await_args_list[0].kwargs
    assert snap_call["tool"] == "browser_run_code_unsafe"
    assert 'locator("img#captcha-img")' in snap_call["arguments"]["code"]
    assert "screenshot" in snap_call["arguments"]["code"]
    # 校验输入调用
    type_call = inv.invoke.await_args_list[1].kwargs
    assert type_call["tool"] == "browser_type"
    assert type_call["arguments"]["target"] == "input#captcha-input"
    assert type_call["arguments"]["text"] == "PRINGSEWU"


@pytest.mark.asyncio
async def test_execute_step_solve_captcha_fast_path_tiny_ocr() -> None:
    inv = MagicMock()

    async def _invoke(
        *, tool: str, arguments: dict[str, object], **kwargs: object
    ) -> McpToolResult:
        if tool == "browser_run_code_unsafe":
            return McpToolResult(
                ok=True,
                output={"status": "solved", "text": "KAPUAS", "source": "tiny_ocr"},
                stdout="",
                duration_ms=12,
            )
        if tool == "browser_type":
            return McpToolResult(ok=True, output={}, stdout="Typed text", duration_ms=5)
        return McpToolResult(ok=True, output={}, stdout="", duration_ms=5)

    inv.invoke = AsyncMock(side_effect=_invoke)
    mock_solver = AsyncMock(return_value="SHOULD_NOT_BE_CALLED")

    step = _step(
        json.dumps(
            {
                "tool": "browser_solve_captcha",
                "arguments": {
                    "image_selector": "img#captcha-img",
                    "input_selector": "input#captcha-input",
                    "force_uppercase": True,
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        captcha_solver=mock_solver,
    )
    assert result.outcome == StepOutcome.PASS
    # 干净的快路径 OCR 绝不该调用视觉 LLM
    assert mock_solver.await_count == 0
    assert inv.invoke.await_count == 2
    type_call = inv.invoke.await_args_list[1].kwargs
    assert type_call["tool"] == "browser_type"
    assert type_call["arguments"]["text"] == "KAPUAS"


@pytest.mark.asyncio
async def test_execute_step_solve_captcha_math_fast_path() -> None:
    inv = MagicMock()

    async def _invoke(
        *, tool: str, arguments: dict[str, object], **kwargs: object
    ) -> McpToolResult:
        if tool == "browser_run_code_unsafe":
            return McpToolResult(
                ok=True,
                output={"status": "solved", "text": "42", "source": "local_math"},
                stdout="",
                duration_ms=10,
            )
        if tool == "browser_type":
            return McpToolResult(ok=True, output={}, stdout="Typed text", duration_ms=5)
        return McpToolResult(ok=True, output={}, stdout="", duration_ms=5)

    inv.invoke = AsyncMock(side_effect=_invoke)
    mock_solver = AsyncMock(return_value="SHOULD_NOT_BE_CALLED")

    step = _step(
        json.dumps(
            {
                "tool": "browser_solve_captcha",
                "arguments": {
                    "image_selector": "img#math-captcha",
                    "input_selector": "input#answer",
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        captcha_solver=mock_solver,
    )
    assert result.outcome == StepOutcome.PASS
    assert mock_solver.await_count == 0
    type_call = inv.invoke.await_args_list[1].kwargs
    assert type_call["arguments"]["text"] == "42"


@pytest.mark.asyncio
async def test_execute_step_solve_captcha_legacy_alias() -> None:
    test_image_bytes = b"sample-bytes"
    b64_image = base64.b64encode(test_image_bytes).decode("ascii")

    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={"result": b64_image}, stdout="", duration_ms=15)
    )
    mock_solver = AsyncMock(return_value="KODECAP")

    step = _step(
        json.dumps(
            {
                "tool": "browser.solve_captcha",
                "arguments": {
                    "image_selector": "img.captcha",
                    "input_selector": "input.captcha",
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        captcha_solver=mock_solver,
    )
    assert result.outcome == StepOutcome.PASS
    mock_solver.assert_awaited_once_with(test_image_bytes, False)


@pytest.mark.asyncio
async def test_execute_step_solve_captcha_no_llm_fails() -> None:
    inv = MagicMock()
    step = _step(
        json.dumps(
            {
                "tool": "browser_solve_captcha",
                "arguments": {
                    "image_selector": "img#captcha",
                    "input_selector": "input#captcha",
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        captcha_solver=None,
    )
    assert result.outcome == StepOutcome.FAIL
    assert "LLM_NOT_READY" in (result.error_message or "")


@pytest.mark.asyncio
async def test_execute_step_solve_captcha_with_frame_selector() -> None:
    test_image_bytes = b"framed-captcha"
    b64_image = base64.b64encode(test_image_bytes).decode("ascii")

    inv = MagicMock()

    async def _invoke(
        *, tool: str, arguments: dict[str, object], **kwargs: object
    ) -> McpToolResult:
        if tool == "browser_run_code_unsafe":
            return McpToolResult(ok=True, output={"result": b64_image}, stdout="", duration_ms=20)
        return McpToolResult(ok=True, output={}, stdout="ok", duration_ms=10)

    inv.invoke = AsyncMock(side_effect=_invoke)
    mock_solver = AsyncMock(return_value="FRAMED1")

    step = _step(
        json.dumps(
            {
                "tool": "browser_solve_captcha",
                "arguments": {
                    "image_selector": "img#modal-captcha",
                    "input_selector": "input#modal-code",
                    "frame_selector": "iframe#modal-frame",
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        captcha_solver=mock_solver,
    )
    assert result.outcome == StepOutcome.PASS
    # 校验 snapshot 代码里的帧链
    snap_call = inv.invoke.await_args_list[0].kwargs
    assert 'frameLocator("iframe#modal-frame")' in snap_call["arguments"]["code"]
    # 校验输入代码里经 _handle_frame_operation 的帧链
    type_call = inv.invoke.await_args_list[1].kwargs
    assert type_call["tool"] == "browser_run_code_unsafe"
    assert 'frameLocator("iframe#modal-frame")' in type_call["arguments"]["code"]
    assert 'locator("input#modal-code")' in type_call["arguments"]["code"]
    assert 'fill("FRAMED1")' in type_call["arguments"]["code"]


@pytest.mark.asyncio
async def test_execute_step_solve_captcha_retry_on_empty() -> None:
    test_image_bytes = b"captcha-retry-bytes"
    b64_image = base64.b64encode(test_image_bytes).decode("ascii")

    inv = MagicMock()
    calls: list[str] = []

    async def _invoke(
        *, tool: str, arguments: dict[str, object], **kwargs: object
    ) -> McpToolResult:
        calls.append(tool)
        if tool == "browser_run_code_unsafe":
            return McpToolResult(ok=True, output={"result": b64_image}, stdout="", duration_ms=20)
        return McpToolResult(ok=True, output={}, stdout="ok", duration_ms=10)

    inv.invoke = AsyncMock(side_effect=_invoke)
    mock_solver = AsyncMock(side_effect=["", "SOLVED2"])

    step = _step(
        json.dumps(
            {
                "tool": "browser_solve_captcha",
                "arguments": {
                    "image_selector": "img#captcha",
                    "input_selector": "input#code",
                    "refresh_target": "button#reload-captcha",
                    "max_retries": 2,
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        captcha_solver=mock_solver,
    )
    assert result.outcome == StepOutcome.PASS
    assert mock_solver.await_count == 2
    assert "browser_click" in calls


@pytest.mark.asyncio
async def test_execute_step_solve_captcha_with_captcha_type() -> None:
    test_image_bytes = b"sample-math-bytes"
    b64_image = base64.b64encode(test_image_bytes).decode("ascii")

    inv = MagicMock()
    inv.invoke = AsyncMock(
        return_value=McpToolResult(ok=True, output={"result": b64_image}, stdout="", duration_ms=10)
    )
    mock_solver = AsyncMock(return_value="12")

    step = _step(
        json.dumps(
            {
                "tool": "browser_solve_captcha",
                "arguments": {
                    "image_selector": "img#math-captcha",
                    "input_selector": "input#math-result",
                    "captcha_type": "math",
                    "force_uppercase": False,
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        captcha_solver=mock_solver,
    )
    assert result.outcome == StepOutcome.PASS
    assert mock_solver.await_count == 1
    mock_solver.assert_awaited_with(test_image_bytes, False, captcha_type="math")

    type_call = inv.invoke.await_args_list[1].kwargs
    assert type_call["tool"] == "browser_type"
    assert type_call["arguments"]["target"] == "input#math-result"
    assert type_call["arguments"]["text"] == "12"


@pytest.mark.asyncio
async def test_execute_step_solve_captcha_retry_on_transient_exception() -> None:
    test_image_bytes = b"flaky-captcha-bytes"
    b64_snap = base64.b64encode(test_image_bytes).decode("ascii")

    inv = MagicMock()

    async def _invoke(
        *, tool: str, arguments: dict[str, object], **kwargs: object
    ) -> McpToolResult:
        if tool == "browser_run_code_unsafe":
            return McpToolResult(ok=True, output={"result": b64_snap}, stdout="", duration_ms=20)
        return McpToolResult(ok=True, output={}, stdout="ok", duration_ms=5)

    inv.invoke = AsyncMock(side_effect=_invoke)

    mock_solver = AsyncMock(
        side_effect=[
            RuntimeError("Unable to process input image. Please retry"),
            "RECOVERED",
        ]
    )

    step = _step(
        json.dumps(
            {
                "tool": "browser_solve_captcha",
                "arguments": {
                    "image_selector": "img#captcha",
                    "input_selector": "input#captcha",
                    "refresh_target": "button#reload",
                    "max_retries": 2,
                },
            }
        ),
        provider="playwright-mcp",
        target=TargetKind.FE_WEB,
    )
    result = await execute_step(
        invoker=inv,
        test_step=step,
        run_id="r",
        workspace_id="w",
        actor_user_id="u",
        routing_overrides=None,
        captcha_solver=mock_solver,
    )
    assert result.outcome == StepOutcome.PASS
    assert mock_solver.await_count == 2
    assert result.mcp_result is not None
    assert result.mcp_result.output["solved_text"] == "RECOVERED"


async def test_extract_b64_screenshot_playwright_mcp_markdown() -> None:
    test_bytes = b"real-png-bytes-123456"
    b64_raw = base64.b64encode(test_bytes).decode("ascii")

    # Playwright MCP 的 markdown 格式，其中 JS 片段含逗号与 "base64"
    stdout = f"""### Result
"{b64_raw}"
### Ran Playwright code
```js
await (async (page) => {{
    const target = page.locator("#img-captcha");
    img.addEventListener("load", () => resolve(true), {{ once: true }});
    const buf = await target.screenshot({{ type: "png" }});
    return buf.toString("base64");
}})(page);
```"""
    res = McpToolResult(ok=True, output={}, stdout=stdout, duration_ms=10)
    assert _extract_b64_screenshot(res, "#img-captcha") == test_bytes


async def test_extract_b64_screenshot_playwright_mcp_data_url() -> None:
    test_bytes = b"real-canvas-bytes-789"
    b64_raw = base64.b64encode(test_bytes).decode("ascii")
    b64_data_url = f"data:image/png;base64,{b64_raw}"

    stdout = f"""### Result
"{b64_data_url}"
### Ran Playwright code
```js
await (async (page) => {{ return "base64,sample"; }})(page);
```"""
    res = McpToolResult(ok=True, output={}, stdout=stdout, duration_ms=10)
    assert _extract_b64_screenshot(res, "#img-captcha") == test_bytes


async def test_extract_b64_screenshot_structured_output() -> None:
    test_bytes = b"direct-output-bytes"
    b64_raw = base64.b64encode(test_bytes).decode("ascii")
    res = McpToolResult(ok=True, output={"result": b64_raw}, stdout="", duration_ms=10)
    assert _extract_b64_screenshot(res, "#img-captcha") == test_bytes


async def test_extract_b64_screenshot_invalid_base64_raises() -> None:
    res = McpToolResult(
        ok=True, output={}, stdout='### Result\n"not-valid-base64-$$$"\n', duration_ms=10
    )
    with pytest.raises(McpToolFailed, match="Failed to decode CAPTCHA screenshot"):
        _extract_b64_screenshot(res, "#img-captcha")


async def test_extract_b64_screenshot_empty_raises() -> None:
    res = McpToolResult(ok=True, output={"result": ""}, stdout="", duration_ms=10)
    with pytest.raises(McpToolFailed, match="Empty screenshot buffer captured"):
        _extract_b64_screenshot(res, "#img-captcha")
