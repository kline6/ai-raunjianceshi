"""纯 UAT 文档组装器——确定性、不依赖 ORM、不用 LLM。

接受已载入的结构化输入（``CaseInput``）并产出
``UatDocument``，由渲染器转成 PDF。无数据库、无 IO——因此
可以用手工构造的夹具做单元测试，就像 ``junit_report_service.render_junit`` 一样。

任一步骤为 ERROR/FAIL -> FAILED。缺少执行记录或未执行完毕 -> NOT RUN。
全部步骤 PASS 才是 PASSED。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from divine_shared.domain.enums import StepOutcome

Locale = Literal["zh", "en"]
Status = Literal["PASSED", "FAILED", "NOT RUN"]

_STEP_LABELS = {
    "zh": {StepOutcome.PASS: "通过", StepOutcome.FAIL: "失败", StepOutcome.ERROR: "执行错误",
           StepOutcome.SKIP: "已跳过", StepOutcome.PENDING: "待执行"},
    "en": {StepOutcome.PASS: "Passed", StepOutcome.FAIL: "Failed", StepOutcome.ERROR: "Execution error",
           StepOutcome.SKIP: "Skipped", StepOutcome.PENDING: "Pending"},
}


@dataclass
class StepInput:
    order: int
    action: str
    expected: str


@dataclass
class CaseInput:
    title: str
    suite_name: str
    modul_fitur: str
    steps: list[StepInput]
    run_outcomes: list[StepOutcome]  # 该用例最近执行的步骤结果（[] = 未执行）
    evidence: list[str]  # data: URI（由载入器解析）
    run_details: list[str] = field(default_factory=list)


@dataclass
class UatRow:
    no: int
    modul_fitur: str
    test_case: str
    steps: list[str]
    results: list[str]
    status: Status
    evidence: list[str]
    expected: list[str] = field(default_factory=list)


@dataclass
class UatSection:
    module_name: str
    rows: list[UatRow] = field(default_factory=list)


@dataclass
class UatDocument:
    title: str
    generated_at: str
    locale: Locale = "zh"
    pass_pct: int = 0
    sections: list[UatSection] = field(default_factory=list)


def _rollup(outcomes: list[StepOutcome], step_count: int) -> Status:
    if any(o in (StepOutcome.ERROR, StepOutcome.FAIL) for o in outcomes):
        return "FAILED"
    if not outcomes or len(outcomes) < step_count or any(o != StepOutcome.PASS for o in outcomes):
        return "NOT RUN"
    return "PASSED"


def _actual_results(case: CaseInput, locale: Locale) -> list[str]:
    # RunStep.step_order is global to the run, not the local TestStep.order.
    results: list[str] = []
    for index, outcome in enumerate(case.run_outcomes):
        label = _STEP_LABELS[locale][outcome]
        detail = case.run_details[index].strip() if index < len(case.run_details) else ""
        if detail:
            detail = " ".join(detail.split())
            detail = detail[:119] + "…" if len(detail) > 120 else detail
            if "LLM_NOT_READY" in detail:
                label = "未执行" if locale == "zh" else "Not executed"
            label = f"{label} · {detail}"
        results.append(label)
    while len(results) < len(case.steps):
        results.append("未执行" if locale == "zh" else "Not run")
    return results


def assemble_document(
    *, title: str, locale: Locale = "zh", generated_at: str, cases: list[CaseInput]
) -> UatDocument:
    """把用例按测试集分组为节，并计算状态 + 通过率。"""
    order: list[str] = []
    sections: dict[str, UatSection] = {}
    passed = 0
    for case in cases:
        if case.suite_name not in sections:
            order.append(case.suite_name)
            sections[case.suite_name] = UatSection(module_name=case.suite_name)
        section = sections[case.suite_name]
        status = _rollup(case.run_outcomes, len(case.steps))
        if status == "PASSED":
            passed += 1
        ordered = sorted(case.steps, key=lambda s: s.order)
        section.rows.append(
            UatRow(
                no=len(section.rows) + 1,
                modul_fitur=case.modul_fitur,
                test_case=case.title,
                steps=[s.action for s in ordered],
                expected=[s.expected for s in ordered],
                results=_actual_results(case,locale),
                status=status,
                evidence=case.evidence,
            )
        )
    pass_pct = round(passed * 100 / len(cases)) if cases else 0
    return UatDocument(
        title=title,
        generated_at=generated_at,
        locale=locale,
        pass_pct=pass_pct,
        sections=[sections[name] for name in order],
    )
