"""一次执行的 JUnit XML 报告——CI 可消费的整体结果（#2，QA 自动化视角）。

把一次执行中的每个 Divine 测试用例映射为一个 JUnit ``<testcase>``，汇总其
``RunStep`` 结果：任一步骤出错为 ERROR，任一步骤失败为 FAILURE，
所有步骤都跳过/待定为 SKIPPED，否则 PASS。``time`` 是各步骤耗时之和。
纯函数、确定性、不用 LLM——只是持久化执行步骤的函数，无 LLM。输出可被 Jenkins / GitHub-Actions
消费，使一次 Divine 执行能为 CI 流水线做门禁（``<testsuites><testsuite><testcase>``）。

渲染器接受结构化的 ``_StepLike`` 协议（不是 ORM 行），因此
无需数据库即可单元测试；``RunStep`` 模型满足该协议。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol
from xml.etree.ElementTree import Element, SubElement, tostring

from divine_shared.domain.enums import StepOutcome

# 当某用例的**全部**步骤都落在该集合时，该用例计为「跳过」的结果集合。
_SKIP_OUTCOMES: frozenset[StepOutcome] = frozenset({StepOutcome.SKIP, StepOutcome.PENDING})


class _StepLike(Protocol):
    """渲染器所需的 ``RunStep`` 结构化视图（使其不依赖 ORM）。"""

    case_id: str
    step_order: int
    outcome: StepOutcome
    duration_ms: int | None
    error_message: str | None


def _fmt_time(ms_total: int) -> str:
    """毫秒 → JUnit 秒字符串（3 位小数），如 ``1500`` → ``"1.500"``。"""
    return f"{ms_total / 1000.0:.3f}"


class _CaseRollup:
    """把一个 Divine 用例的步骤累积成单个 JUnit testcase 判定。"""

    __slots__ = (
        "_errored",
        "_failed",
        "_message",
        "_non_skip",
        "_reported_duration_ms",
        "_step_duration_ms",
        "public_id",
    )

    def __init__(self, public_id: str) -> None:
        self.public_id = public_id
        self._step_duration_ms = 0
        self._reported_duration_ms: int | None = None
        self._errored = False
        self._failed = False
        self._non_skip = False  # 任一步骤跑出非跳过/待定的结果
        self._message: str | None = None

    def add(self, step: _StepLike) -> None:
        self._step_duration_ms += step.duration_ms or 0
        snapshot = getattr(step, "state_snapshot", None)
        reported = snapshot.get("caseDurationMs") if isinstance(snapshot, dict) else None
        if self._reported_duration_ms is None and type(reported) is int and reported > 0:
            self._reported_duration_ms = reported
        if step.outcome is StepOutcome.ERROR:
            self._errored = True
            self._non_skip = True
            self._remember(step.error_message)
        elif step.outcome is StepOutcome.FAIL:
            self._failed = True
            self._non_skip = True
            self._remember(step.error_message)
        elif step.outcome not in _SKIP_OUTCOMES:
            self._non_skip = True

    @property
    def duration_ms(self) -> int:
        return self._reported_duration_ms or self._step_duration_ms

    def _remember(self, message: str | None) -> None:
        # 保留第一个失败/出错步骤的消息——那才是根因信号。
        if self._message is None:
            self._message = message or ""

    @property
    def verdict(self) -> str:
        """``error`` / ``failure`` / ``skipped`` / ``passed`` 之一。

                ERROR 优先于 FAIL（出错步骤是比断言失败更硬的故障）。
                只有当没有任何步骤产生真实结果
                （全部跳过/待定）时，用例才为 ``skipped``。
        """
        if self._errored:
            return "error"
        if self._failed:
            return "failure"
        if not self._non_skip:
            return "skipped"
        return "passed"

    @property
    def message(self) -> str:
        return self._message or ""


def render_junit(run_name: str, steps: Sequence[tuple[_StepLike, str]]) -> str:
    """把一次执行的步骤渲染为 JUnit XML 文档。

        ``steps`` 是 ``(run_step, case_public_id)`` 对的序列（如
        ``RunRepo.get_steps_with_case_public_id`` 返回的那样）。步骤按用例
        分组为 testcase，保留用例首次出现的顺序，并按
        ``step_order`` 排序每个用例内的步骤。零步骤的执行渲染出空（但合法）的测试集。
    """
    # 分组时保留用例首次出现顺序；用例内步骤按 order 排序。
    order: list[str] = []
    grouped: dict[str, _CaseRollup] = {}
    by_case: dict[str, list[_StepLike]] = {}
    for step, public_id in steps:
        if step.case_id not in grouped:
            order.append(step.case_id)
            grouped[step.case_id] = _CaseRollup(public_id)
            by_case[step.case_id] = []
        by_case[step.case_id].append(step)
    for case_id in order:
        for step in sorted(by_case[case_id], key=lambda s: s.step_order):
            grouped[case_id].add(step)

    rollups = [grouped[cid] for cid in order]
    tests = len(rollups)
    failures = sum(1 for r in rollups if r.verdict == "failure")
    errors = sum(1 for r in rollups if r.verdict == "error")
    skipped = sum(1 for r in rollups if r.verdict == "skipped")
    total_ms = sum(r.duration_ms for r in rollups)

    suites_attrs = {
        "name": run_name,
        "tests": str(tests),
        "failures": str(failures),
        "errors": str(errors),
        "skipped": str(skipped),
        "time": _fmt_time(total_ms),
    }
    root = Element("testsuites", suites_attrs)
    suite = SubElement(root, "testsuite", suites_attrs)
    for r in rollups:
        tc = SubElement(
            suite,
            "testcase",
            {"name": r.public_id, "classname": run_name, "time": _fmt_time(r.duration_ms)},
        )
        verdict = r.verdict
        if verdict == "error":
            SubElement(tc, "error", {"message": r.message}).text = r.message or None
        elif verdict == "failure":
            SubElement(tc, "failure", {"message": r.message}).text = r.message or None
        elif verdict == "skipped":
            SubElement(tc, "skipped")
    body = tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body
