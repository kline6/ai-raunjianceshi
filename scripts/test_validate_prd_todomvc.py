# ruff: noqa: RUF001
from scripts.validate_prd_todomvc import parse_step


def test_whitespace_only_accepts_actual_deepseek_wording() -> None:
    action = "待办列表为空，在顶部输入框输入三个空格「   」后按 Enter 键"
    expected = "待办列表仍为空，未新增任何待办事项"
    assert parse_step(action, expected)["spaces"] == (None, "   ", [])
    assert "spaces" not in parse_step(action, expected + "，输入框被清空")


def test_exact_quoted_trim_is_one_observation_not_two() -> None:
    action = "应用顶部输入框输入「  样例  」并按 Enter"
    assert parse_step(action, "列表条目内容为「样例」")["trim"] == (None, "  样例  ", ["样例"])
    assert "trim" not in parse_step(action, "列表出现「  样例  」")


def test_manually_clicking_does_not_prove_initial_focus() -> None:
    action = "打开 TodoMVC 页面并点击顶部输入框"
    expected = "顶部输入框获得焦点"
    assert "focus" not in parse_step(action, expected)
