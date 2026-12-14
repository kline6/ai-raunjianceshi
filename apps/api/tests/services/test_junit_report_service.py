"""render_junit 的单元测试 —— 纯函数、无数据库、确定性（ZERO 级）。

测试了每个用例的汇总（错误 > 失败 > 跳过 > 通过），套件级别的总计属性，时间累加，消息捕获，以及 XML 转义。使用了一个 tiny 的数据类，该数据类满足了 `_StepLike` 协议，因此无需 ORM/会话。
"""

from __future__ import annotations

from dataclasses import dataclass
from xml.etree.ElementTree import fromstring

from divine_api.services.junit_report_service import render_junit
from divine_shared.domain.enums import StepOutcome


@dataclass
class _Step:
    case_id: str
    step_order: int
    outcome: StepOutcome
    duration_ms: int | None
    error_message: str | None = None


def _steps(*rows: _Step) -> list[tuple[_Step, str]]:
    """将每个步骤与一个用例公共 ID（TC-<case_id-suffix>）配对。"""
    return [(s, f"TC-{s.case_id}") for s in rows]


def test_passed_case_has_no_child_nodes() -> None:
    xml = render_junit(
        "smoke",
        _steps(
            _Step("a", 1, StepOutcome.PASS, 100),
            _Step("a", 2, StepOutcome.PASS, 150),
        ),
    )
    root = fromstring(xml)
    assert root.tag == "testsuites"
    assert root.attrib["tests"] == "1"
    assert root.attrib["failures"] == "0"
    assert root.attrib["errors"] == "0"
    assert root.attrib["skipped"] == "0"
    assert root.attrib["time"] == "0.250"
    case = root.find("./testsuite/testcase")
    assert case is not None
    assert case.attrib["name"] == "TC-a"
    assert case.attrib["classname"] == "smoke"
    assert case.attrib["time"] == "0.250"
    assert list(case) == []  # 无失败/错误/跳过子用例


def test_failure_when_any_step_fails() -> None:
    xml = render_junit(
        "smoke",
        _steps(
            _Step("a", 1, StepOutcome.PASS, 100),
            _Step("a", 2, StepOutcome.FAIL, 50, error_message="expected 200 got 500"),
        ),
    )
    root = fromstring(xml)
    assert root.attrib["tests"] == "1"
    assert root.attrib["failures"] == "1"
    assert root.attrib["errors"] == "0"
    failure = root.find("./testsuite/testcase/failure")
    assert failure is not None
    assert failure.attrib["message"] == "expected 200 got 500"


def test_error_outranks_failure() -> None:
    """一个带有 ERROR 和 FAIL 步骤的用例被视为错误，而不是失败。"""
    xml = render_junit(
        "smoke",
        _steps(
            _Step("a", 1, StepOutcome.FAIL, 10, error_message="assertion failed"),
            _Step("a", 2, StepOutcome.ERROR, 10, error_message="connection refused"),
        ),
    )
    root = fromstring(xml)
    assert root.attrib["failures"] == "0"
    assert root.attrib["errors"] == "1"
    err = root.find("./testsuite/testcase/error")
    assert err is not None
    # 首次失败的步骤消息获胜（根据 step_order，FAIL 先出现）
    assert err.attrib["message"] == "assertion failed"


def test_all_skipped_case_is_skipped() -> None:
    """零级纯文本用例：每个步骤 SKIP/PENDING → 跳过测试用例。"""
    xml = render_junit(
        "smoke",
        _steps(
            _Step("a", 1, StepOutcome.SKIP, 0),
            _Step("a", 2, StepOutcome.PENDING, 0),
        ),
    )
    root = fromstring(xml)
    assert root.attrib["tests"] == "1"
    assert root.attrib["skipped"] == "1"
    assert root.find("./testsuite/testcase/skipped") is not None


def test_partial_skip_with_a_pass_is_not_skipped() -> None:
    xml = render_junit(
        "smoke",
        _steps(
            _Step("a", 1, StepOutcome.SKIP, 0),
            _Step("a", 2, StepOutcome.PASS, 30),
        ),
    )
    root = fromstring(xml)
    assert root.attrib["skipped"] == "0"
    case = root.find("./testsuite/testcase")
    assert case is not None
    assert list(case) == []  # 通过


def test_multi_case_tally_and_order() -> None:
    xml = render_junit(
        "regression",
        _steps(
            _Step("a", 1, StepOutcome.PASS, 100),
            _Step("b", 1, StepOutcome.FAIL, 200, error_message="boom"),
            _Step("c", 1, StepOutcome.ERROR, 50, error_message="oops"),
            _Step("d", 1, StepOutcome.SKIP, 0),
        ),
    )
    root = fromstring(xml)
    assert root.attrib["tests"] == "4"
    assert root.attrib["failures"] == "1"
    assert root.attrib["errors"] == "1"
    assert root.attrib["skipped"] == "1"
    assert root.attrib["time"] == "0.350"
    names = [tc.attrib["name"] for tc in root.findall("./testsuite/testcase")]
    assert names == ["TC-a", "TC-b", "TC-c", "TC-d"]  # 首次出现的顺序保持


def test_steps_sorted_by_order_within_case() -> None:
    """乱序的步骤行仍然可以正确求和/得出结论（按 step_order 排序后）。"""
    xml = render_junit(
        "smoke",
        _steps(
            _Step("a", 2, StepOutcome.FAIL, 50, error_message="second"),
            _Step("a", 1, StepOutcome.PASS, 100, error_message=None),
        ),
    )
    root = fromstring(xml)
    failure = root.find("./testsuite/testcase/failure")
    assert failure is not None
    assert failure.attrib["message"] == "second"
    testcase = root.find("./testsuite/testcase")
    assert testcase is not None
    assert testcase.attrib["time"] == "0.150"


def test_empty_run_is_valid_empty_suite() -> None:
    xml = render_junit("smoke", [])
    root = fromstring(xml)
    assert root.attrib["tests"] == "0"
    assert root.find("./testsuite") is not None
    assert root.findall("./testsuite/testcase") == []


def test_xml_escapes_special_chars_in_message() -> None:
    xml = render_junit(
        "smoke",
        _steps(_Step("a", 1, StepOutcome.FAIL, 10, error_message='<bad> & "quote"')),
    )
    # 解析无错误 → 正确转义。
    root = fromstring(xml)
    failure = root.find("./testsuite/testcase/failure")
    assert failure is not None
    assert failure.attrib["message"] == '<bad> & "quote"'
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?>')
