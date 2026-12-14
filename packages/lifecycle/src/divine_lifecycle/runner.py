"""执行导出的测试文件并收集结构化结果。

每个 ``TCxxx.py`` 都能独立运行（其 ``__main__`` 会调用测试函数），因此我们用
当前解释器执行它、捕获 stdout/stderr，并把退出码映射为 :class:`TestResult`。
非零退出（例如 ``AssertionError``）变为 ``FAILED``，捕获到的 traceback 作为
错误信息。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import TYPE_CHECKING

from divine_lifecycle.models import PlanCase, StepResult, TestOutcome, TestResult

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _artifact_paths(video: str, screenshot: str) -> list[str]:
    return [path for path in (video, screenshot) if path]


def _collect_steps(
    case: PlanCase, test_dir: Path, outcome: TestOutcome
) -> tuple[list[StepResult], str, str]:
    """读取测试的 ``<TC>.result.json`` 旁车文件（前端），或从计划推导
    步骤（后端）。返回 (steps, video_path, screenshot_path)。"""
    sidecar = test_dir / f"{case.id}.result.json"
    if sidecar.is_file():
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
        steps = [
            StepResult(
                index=int(s.get("index", i + 1)),
                type=str(s.get("type", "action")),
                description=str(s.get("description", "")),
                status=_as_outcome(str(s.get("status", "PASSED"))),
                screenshot_path=str(s.get("screenshot") or ""),
            )
            for i, s in enumerate(data.get("steps", []) or [])
            if isinstance(s, dict)
        ]
        return steps, str(data.get("video") or ""), str(data.get("screenshot") or "")
    # 后端（无旁车文件）：由计划步骤推导，并标记最后失败的那步，
    # 使 Steps 面板仍能显示卡在哪里。
    steps = []
    n = len(case.steps)
    for i, ps in enumerate(case.steps):
        st = TestOutcome.PASSED
        if outcome in (TestOutcome.FAILED, TestOutcome.ERROR) and i == n - 1:
            st = outcome
        steps.append(StepResult(index=i + 1, type=ps.type, description=ps.description, status=st))
    return steps, "", ""


def _as_outcome(value: str) -> TestOutcome:
    try:
        return TestOutcome(value.upper())
    except ValueError:
        return TestOutcome.PASSED


def _tail(text: str | None, lines: int = 500) -> str:
    # ponytail：500 行尾部上限让话多的测试不至于把 ingest 载荷撑爆。
    return "\n".join((text or "").strip().splitlines()[-lines:])


def _run_one(
    file_path: Path, python: str, timeout_sec: int, env: dict[str, str] | None = None
) -> tuple[TestOutcome, int, str, str, str]:
    """返回 (outcome, duration_ms, error, stdout_tail, stderr_tail)。"""
    start = time.monotonic()
    process_env = os.environ.copy()
    if env:
        process_env.update(env)
    try:
        proc = subprocess.run(
            [python, str(file_path)],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            cwd=str(file_path.parent),
            env=process_env,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return (
            TestOutcome.ERROR,
            int((time.monotonic() - start) * 1000),
            f"timeout after {timeout_sec}s",
            _tail(out),
            _tail(err),
        )
    duration_ms = int((time.monotonic() - start) * 1000)
    out_tail = _tail(proc.stdout)
    err_tail_full = _tail(proc.stderr)
    if proc.returncode == 0:
        return TestOutcome.PASSED, duration_ms, "", out_tail, err_tail_full
    err = (proc.stderr or "").strip() or (proc.stdout or "").strip() or f"exit {proc.returncode}"
    # 保留最后约 30 行 —— 足以看到断言，又不至于淹没报告。
    err_tail = "\n".join(err.splitlines()[-30:])
    return TestOutcome.FAILED, duration_ms, err_tail, out_tail, err_tail_full


def run_tests(
    cases: list[PlanCase],
    test_dir: Path,
    *,
    selected_ids: list[str] | None = None,
    python: str | None = None,
    timeout_sec: int = 120,
    on_result: Callable[[TestResult], None] | None = None,
    env: dict[str, str] | None = None,
) -> list[TestResult]:
    interpreter = python or sys.executable
    wanted = set(selected_ids) if selected_ids else None
    results: list[TestResult] = []
    for case in cases:
        if wanted is not None and case.id not in wanted:
            continue
        if not case.automation_file:
            result = TestResult(
                test_id=case.id,
                title=case.title,
                description=case.description,
                status=TestOutcome.SKIPPED,
                duration_ms=0,
                error="no automation file exported",
                testing_approach=case.testing_approach,
                test_level=case.test_level,
                framework=case.framework,
            )
            results.append(result)
            if on_result is not None:
                on_result(result)
            continue
        file_path = test_dir / case.automation_file
        outcome, duration_ms, error, out_tail, err_tail = _run_one(
            file_path, interpreter, timeout_sec, env
        )
        steps, video, screenshot = _collect_steps(case, test_dir, outcome)
        artifacts = _artifact_paths(video, screenshot)
        result = TestResult(
            test_id=case.id,
            title=case.title,
            description=case.description,
            status=outcome,
            duration_ms=duration_ms,
            error=error,
            automation_file=case.automation_file,
            stdout=out_tail,
            stderr=err_tail,
            steps=steps,
            video_path=video,
            screenshot_path=screenshot,
            artifacts=artifacts,
            testing_approach=case.testing_approach,
            test_level=case.test_level,
            framework=case.framework,
        )
        results.append(result)
        if on_result is not None:
            on_result(result)
    return results


__all__ = ["run_tests"]
