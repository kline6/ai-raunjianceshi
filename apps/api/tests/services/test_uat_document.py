"""纯汇编测试 — 分组、按节编号、状态汇总、通过率。

不依赖ORM：手工构建的CaseInput fixtures，无DB/session（与junit测试镜像）。"""

from __future__ import annotations

from divine_api.services.uat_document import (
    CaseInput,
    StepInput,
    UatDocument,
    assemble_document,
)
from divine_shared.domain.enums import StepOutcome as SO


def _case(
    title: str,
    suite: str,
    modul: str,
    outcomes: list[SO],
    *,
    evidence: list[str] | None = None,
) -> CaseInput:
    return CaseInput(
        title=title,
        suite_name=suite,
        modul_fitur=modul,
        steps=[StepInput(order=1, action="do a thing", expected="it works")],
        run_outcomes=outcomes,
        evidence=evidence or [],
    )


def test_groups_by_suite_and_numbers_per_section() -> None:
    doc = assemble_document(
        title="UAT Portal",
        locale="zh",
        generated_at="29 Juni 2026",
        cases=[
            _case("Logo", "Login", "Header", [SO.PASS]),
            _case("Form", "Login", "Form", [SO.PASS]),
            _case("Chart", "Dashboard", "Overview", [SO.PASS]),
        ],
    )
    assert [s.module_name for s in doc.sections] == ["Login", "Dashboard"]
    assert [r.no for r in doc.sections[0].rows] == [1, 2]
    assert doc.sections[1].rows[0].no == 1
    assert doc.sections[0].rows[0].modul_fitur == "Header"


def test_status_rollup() -> None:
    doc = assemble_document(
        title="t",
        locale="zh",
        generated_at="x",
        cases=[
            _case("ok", "S", "m", [SO.PASS, SO.PASS]),
            _case("fail", "S", "m", [SO.PASS, SO.FAIL]),
            _case("err", "S", "m", [SO.ERROR]),
            _case("none", "S", "m", []),
            _case("skip", "S", "m", [SO.SKIP, SO.PENDING]),
        ],
    )
    statuses = [r.status for r in doc.sections[0].rows]
    assert statuses == ["PASSED", "FAILED", "FAILED", "NOT RUN", "NOT RUN"]


def test_pass_pct_counts_only_passed_over_total() -> None:
    doc = assemble_document(
        title="t",
        locale="zh",
        generated_at="x",
        cases=[
            _case("a", "S", "m", [SO.PASS]),
            _case("b", "S", "m", [SO.PASS]),
            _case("c", "S", "m", [SO.FAIL]),
            _case("d", "S", "m", []),
        ],
    )
    assert doc.pass_pct == 50  # 2 通过 / 4 总数


def test_steps_and_results_preserved_in_order() -> None:
    c = CaseInput(
        title="multi",
        suite_name="S",
        modul_fitur="m",
        steps=[
            StepInput(order=2, action="second", expected="r2"),
            StepInput(order=1, action="first", expected="r1"),
        ],
        run_outcomes=[SO.PASS],
        evidence=[],
    )
    doc = assemble_document(title="t", locale="zh", generated_at="x", cases=[c])
    row = doc.sections[0].rows[0]
    assert row.steps == ["first", "second"]  # 按顺序排序
    assert row.expected == ["r1", "r2"]
    assert row.results == ["通过", "未执行"]
    assert row.status == "NOT RUN"


def test_empty_selection_is_empty_doc_100_guard() -> None:
    doc = assemble_document(title="t", locale="zh", generated_at="x", cases=[])
    assert doc.sections == []
    assert doc.pass_pct == 0


def test_locale_defaults_to_chinese() -> None:
    # 默认语言从 id 换成 zh - 调用方不传 locale 时报告必须是简体中文。
    assert assemble_document(title="t", generated_at="x", cases=[]).locale == "zh"
    assert UatDocument(title="t", generated_at="x").locale == "zh"


def test_observed_error_does_not_replace_expected() -> None:
    case = _case("健康检查", "S", "m", [SO.FAIL])
    case.run_details = ["jsonpath $.status: 'ok' != 'broken'"]
    doc = assemble_document(title="t", generated_at="x", cases=[case])
    row = doc.sections[0].rows[0]
    assert row.expected == ["it works"]
    assert row.results == ["失败 · jsonpath $.status: 'ok' != 'broken'"]
    assert row.status == "FAILED" and doc.pass_pct == 0
