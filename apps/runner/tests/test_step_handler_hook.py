"""M1d-10 runner 步骤失败钩子的测试。

覆盖两个面：

* :func:`divine_runner.handlers.step_handler.on_run_step_failed` —— 直接的
  单测，断言钩子「不抛异常」的契约，并确认它把
  ``run_step.id`` 转交给注入的自动归集器。

* :func:`divine_runner.jobs.run_test_case.run_test_case` orchestrator ——
  端到端 fixture 驱动测试，断言在 ``StepOutcome.FAIL`` 时 orchestrator
  会取 ``ctx['defect_auto_filer']``，并以插入的 ``RunStep.id`` 调用
  :meth:`file_for_failed_step`。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from divine_runner.handlers.step_handler import on_run_step_failed
from divine_runner.jobs.run_test_case import run_test_case
from divine_shared.domain.enums import DiagnosisKind, Severity

pytestmark = pytest.mark.asyncio


class _RecordingAutoFiler:
    """记录每次调用的 ``DefectAutoFiler`` 替身。"""

    def __init__(
        self,
        *,
        returns: Any = None,
        raises: type[Exception] | None = None,
    ) -> None:
        self.calls: list[str] = []
        self._returns = returns
        self._raises = raises

    async def file_for_failed_step(self, run_step_id: str) -> Any:
        self.calls.append(run_step_id)
        if self._raises is not None:
            raise self._raises("synthetic")
        return self._returns


def _fake_run_step(run_step_id: str = "rs_1") -> MagicMock:
    rs = MagicMock()
    rs.id = run_step_id
    return rs


# ---------------------------------------------------------------------------
# 钩子单测
# ---------------------------------------------------------------------------


async def test_on_run_step_failed_calls_auto_filer_with_step_id() -> None:
    rs = _fake_run_step("rs_42")
    filer = _RecordingAutoFiler()
    await on_run_step_failed(auto_filer=filer, run_step=rs)  # type: ignore[arg-type]
    assert filer.calls == ["rs_42"]


async def test_on_run_step_failed_no_auto_filer_is_noop() -> None:
    """``auto_filer=None`` 不得抛异常 —— runner 独立部署时的情形。"""
    await on_run_step_failed(auto_filer=None, run_step=_fake_run_step())


async def test_on_run_step_failed_swallows_auto_filer_exception() -> None:
    """自动归集器的异常绝不允许冒泡进 runner orchestrator。"""
    filer = _RecordingAutoFiler(raises=RuntimeError)
    # 不得抛出。
    await on_run_step_failed(auto_filer=filer, run_step=_fake_run_step())  # type: ignore[arg-type]
    assert filer.calls == ["rs_1"]


async def test_on_run_step_failed_logs_when_defect_inserted() -> None:
    """插入成功的分支返回 Defect —— 钩子只记日志，不抛。"""
    defect = MagicMock()
    defect.id = "def_1"
    defect.severity = Severity.HIGH
    defect.agent_diagnosis_kind = DiagnosisKind.INFRA
    filer = _RecordingAutoFiler(returns=defect)
    await on_run_step_failed(auto_filer=filer, run_step=_fake_run_step())  # type: ignore[arg-type]


async def test_on_run_step_failed_handles_none_return_from_filer() -> None:
    """去重分支返回 None —— 钩子不得崩。"""
    filer = _RecordingAutoFiler(returns=None)
    await on_run_step_failed(auto_filer=filer, run_step=_fake_run_step("rs_dup"))  # type: ignore[arg-type]
    assert filer.calls == ["rs_dup"]


# ---------------------------------------------------------------------------
# orchestrator 集成：FAIL 时调用 ctx['defect_auto_filer']
# ---------------------------------------------------------------------------


async def test_run_test_case_invokes_auto_filer_on_failed_step(
    stub_ctx_with_run: tuple[dict[str, object], object],
) -> None:
    """3 个 step（PASS、FAIL、PASS）→ 自动归集器只在 FAIL 上被调用一次。"""
    ctx, _ = stub_ctx_with_run
    filer = _RecordingAutoFiler()
    ctx["defect_auto_filer"] = filer
    await run_test_case(ctx, "run-1")
    # 一个 FAIL → 一次自动归集调用。RunStep.id 来自桩件
    # repo 的单调计数器（"rs-0"、"rs-1"、"rs-2"）；第三个 step
    #（下标 2）失败了。
    assert filer.calls == ["rs-2"]


async def test_run_test_case_no_filer_in_ctx_runs_to_completion(
    stub_ctx_with_run: tuple[dict[str, object], object],
) -> None:
    """ctx 里缺 ``defect_auto_filer`` → orchestrator 照样跑完。"""
    ctx, _ = stub_ctx_with_run
    # 没有设置 defect_auto_filer 键。
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "FAIL"
    assert out["failed"] == 1


async def test_run_test_case_auto_filer_raises_does_not_break_run(
    stub_ctx_with_run: tuple[dict[str, object], object],
) -> None:
    """自动归集器炸掉也绝不能污染 run 的终态。"""
    ctx, _ = stub_ctx_with_run
    filer = _RecordingAutoFiler(raises=RuntimeError)
    ctx["defect_auto_filer"] = filer
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "FAIL"
    assert out["failed"] == 1


async def test_run_test_case_non_filer_object_in_ctx_is_skipped(
    stub_ctx_with_run: tuple[dict[str, object], object],
) -> None:
    """ctx 里塞个随机对象（没有 ``file_for_failed_step``）→ 静默跳过。"""
    ctx, _ = stub_ctx_with_run
    ctx["defect_auto_filer"] = object()  # ← 没有 file_for_failed_step
    out = await run_test_case(ctx, "run-1")
    assert out["status"] == "FAIL"
