"""PRD coverage is evidence in the generated steps, never the model's own score."""

from __future__ import annotations

import json

import pytest
from divine_agent.generators.prd import PrdGenerator
from divine_agent.providers.base import CompletionResult, ModelCall, ProviderError
from divine_agent.providers.mock import MockProvider

pytestmark = pytest.mark.asyncio

FORM = (
    "编辑标签。页面加载时，标签输入框自动获得焦点。按 Enter 提交时，去掉首尾空白。"
    "若为空，不创建标签；若不为空，追加到列表末尾，并清空输入框。"
)
CHECKLIST = "验收标准：\n1. 点击结算 → 合计 90 元\n2. 点击取消 → 余额 120 元"
FOCUS = ("打开标签页面", "输入框自动获得焦点")
CLEAR = ("输入「草稿」并按 Enter", "输入框为空")
ORDER = ("列表已有「甲」，输入「乙」并按 Enter", "列表顺序为「甲」、「乙」")
TRIM = ("输入「  乙  」并按 Enter", "新增标签文字为「乙」")
BLANK = ("输入「   」并按 Enter", "不创建标签，数量不变")
PAY = ("点击结算", "合计 90 元")
CANCEL = ("点击取消", "余额 120 元")


def response(*steps: tuple[str, str]) -> CompletionResult:
    return CompletionResult(
        model="mock-1",
        tokens_in=12,
        tokens_out=6,
        cost_usd=0.005,
        content=json.dumps(
            {
                "cases": [
                    {"title": action, "steps": [{"action": action, "expected": expected}]}
                    for action, expected in steps
                ]
            },
            ensure_ascii=False,
        ),
    )


class Script(MockProvider):
    def __init__(self, *results: CompletionResult):
        super().__init__(list(results))
        self.calls: list[ModelCall] = []

    async def complete(self, call: ModelCall) -> CompletionResult:
        self.calls.append(call)
        if not self._scripted or len(self.calls) > len(self._scripted):
            raise ProviderError("CONNECTION_FAILURE", "private provider diagnostics")
        return await super().complete(call)


async def test_repair_only_missing_witnesses_without_rewriting_successes() -> None:
    provider = Script(
        response(FOCUS, CLEAR, ("输入「乙」并按 Enter", "新增条目")),
        response(("打开页面", "输入框应失去焦点"), ORDER, TRIM, BLANK),
    )
    result = await PrdGenerator(provider, model="mock-1").run(FORM, seed=42)
    assert len(provider.calls) == 2
    assert [call.seed for call in provider.calls] == [42, 42]
    assert provider.calls[0].messages[1].content == FORM
    retry = provider.calls[1].messages[1].content
    assert FORM in retry
    assert "[append_order]" in retry and "[trim]" in retry and "[whitespace_only]" in retry
    assert "[initial_focus]" not in retry and "[clear_input]" not in retry
    assert result.coverage.status == "matched"
    assert not result.coverage.missing
    assert len(result.drafts) == 5
    assert [d.steps[0].expected for d in result.drafts[:2]] == [FOCUS[1], CLEAR[1]]
    assert all(d.steps[0].code == "" for d in result.drafts)
    assert result.usage and (result.usage.tokens_in, result.usage.tokens_out) == (24, 12)
    assert result.usage.cost_usd == pytest.approx(0.01)


@pytest.mark.parametrize(
    ("wrong", "key"),
    [
        (("点击输入框", "输入框获得焦点"), "initial_focus"),
        (("打开标签页面", "输入框未获得焦点"), "initial_focus"),
        (("输入「乙」并按 Enter", "列表显示「乙」"), "append_order"),
        ((ORDER[0], "列表顺序为「乙」、「甲」"), "append_order"),
        ((TRIM[0], "新增标签文字为「  乙  」"), "trim"),
        (("输入「乙」并按 Enter", "新增标签文字为「乙」"), "trim"),
        (("输入「」并按 Enter", "不创建标签"), "whitespace_only"),
        (("输入「   」并按 Enter", "创建新标签"), "whitespace_only"),
        (("输入「   」并按 Enter", "输入框为空"), "clear_input"),
        ((CLEAR[0], "输入框不为空"), "clear_input"),
        (("输入「乙」", "输入框为空"), "clear_input"),
    ],
)
async def test_no_false_coverage(wrong: tuple[str, str], key: str) -> None:
    provider = Script(response(wrong), response(wrong))
    result = await PrdGenerator(provider, model="mock-1").run(FORM)
    assert len(provider.calls) == 2
    assert result.coverage.status == "incomplete"
    assert key in result.coverage.missing


@pytest.mark.parametrize("repair", ["offline", "duplicate", "wrong", "truncated", "invalid"])
async def test_partial_failure_keeps_original_assertion_and_reports_gaps(repair: str) -> None:
    results = [response(PAY)]
    if repair == "duplicate":
        results.append(response(PAY))
    elif repair == "wrong":
        results.append(response(("点击取消", "余额 1200 元"), ("点击结算", "合计 99 元")))
    elif repair == "truncated":
        results.append(
            CompletionResult(model="m", content="{", tokens_out=13, finish_reason="length")
        )
    elif repair == "invalid":
        results.append(CompletionResult(model="m", content="not json", tokens_out=13))
    provider = Script(*results)
    result = await PrdGenerator(provider, model="mock-1").run(CHECKLIST)
    assert len(provider.calls) == 2
    assert result.coverage.status == "incomplete"
    assert result.coverage.missing == ["item_2"]
    assert [d.steps[0].expected for d in result.drafts] == [PAY[1]]
    if repair in {"truncated", "invalid"}:
        assert result.usage and result.usage.tokens_out == 19
    assert "private provider diagnostics" not in repr(result)


async def test_no_extra_cost_for_complete_legacy_or_no_room() -> None:
    for text, output, status, limit in [
        (FORM, response(FOCUS, CLEAR, ORDER, TRIM, BLANK), "matched", 5),
        ("Users can checkout", response(PAY), "not_assessed", 20),
        (CHECKLIST, response(PAY), "incomplete", 1),
    ]:
        provider = Script(output)
        result = await PrdGenerator(provider, model="mock-1").run(text, max_cases=limit)
        assert len(provider.calls) == 1
        assert result.coverage.status == status
        assert 1 <= len(result.drafts) <= limit


async def test_wrong_action_and_empty_expected_cannot_pass_explicit_checklist() -> None:
    provider = Script(
        response(("点击充值", "合计 90 元"), ("点击取消", "")),
        response(PAY, CANCEL),
    )
    result = await PrdGenerator(provider, model="mock-1").run(CHECKLIST)
    assert result.coverage.status == "matched"
    assert [(d.steps[0].action, d.steps[0].expected) for d in result.drafts] == [PAY, CANCEL]


async def test_first_call_unavailable_and_empty_checked_output() -> None:
    offline = Script()
    result = await PrdGenerator(offline, model="mock-1").run(FORM)
    assert result.error == "PROVIDER_UNAVAILABLE"
    assert len(offline.calls) == 1
    assert not result.drafts
    provider = Script(response(), response(CANCEL, PAY))
    result = await PrdGenerator(provider, model="mock-1").run(CHECKLIST)
    assert len(provider.calls) == 2
    assert result.coverage.status == "matched"


async def test_duplicate_repair_cannot_take_the_last_available_case_slot() -> None:
    provider = Script(response(PAY), response(PAY, CANCEL))
    result = await PrdGenerator(provider, model="mock-1").run(CHECKLIST, max_cases=2)
    assert result.coverage.status == "matched"
    assert [d.steps[0].expected for d in result.drafts] == [PAY[1], CANCEL[1]]


async def test_independent_unassessed_prose_is_not_discarded_by_form_checks() -> None:
    unrelated = ("点击帮助", "显示操作指南")
    provider = Script(response(FOCUS, CLEAR, ORDER, TRIM, BLANK, unrelated))
    result = await PrdGenerator(provider, model="mock-1").run(FORM + "点击帮助显示操作指南。")
    assert result.coverage.status == "matched"
    assert result.drafts[-1].steps[0].expected == unrelated[1]
    assert "criterion" not in result.drafts[-1].generated_from


NUMBERED = (
    "1. 页面加载时，标签输入框自动获得焦点。\n"
    "2. 列表已有「甲」。在标签输入框输入「乙」，按 Enter 键提交，追加到列表末尾。\n"
    "3. 在标签输入框输入「草稿」，按 Enter 键后应清空输入框。\n"
    "4. 在标签输入框输入「  乙  」，按 Enter 键后去掉首尾空格。\n"
    "5. 在标签输入框中输入三个空格「   」，按 Enter 键时先去除首尾空白，结果为空时不创建标签。"
)


async def test_numbered_examples_lock_exact_input_including_spaces_and_existing_data() -> None:
    first = response(
        FOCUS,
        ("列表已有「新」，输入「乙」并按 Enter", "列表顺序为「新」、「乙」"),
        ("输入「其他」并按 Enter", "输入框为空"),
        ("输入「 乙 」并按 Enter", "新增标签文字为「乙」"),
        ("输入「 」并按 Enter", "不创建标签"),
    )
    provider = Script(first, first)
    result = await PrdGenerator(provider, model="mock-1").run(NUMBERED)
    assert result.coverage.status == "incomplete"
    assert result.coverage.matched == ["initial_focus"]
    assert set(result.coverage.missing) == {
        "append_order",
        "clear_input",
        "trim",
        "whitespace_only",
    }
    recovered = Script(first, response(FOCUS, ORDER, CLEAR, TRIM, BLANK))
    result = await PrdGenerator(recovered, model="mock-1").run(NUMBERED)
    assert result.coverage.status == "matched"
    assert all(
        d.steps[0].action in {item[0] for item in [FOCUS, ORDER, CLEAR, TRIM, BLANK]}
        for d in result.drafts
    )


async def test_quoted_field_names_are_not_input_examples() -> None:
    text = "1. 在「名称」输入框中录入非空文字后按 Enter，提交后清空输入框。"
    provider = Script(response(CLEAR))
    result = await PrdGenerator(provider, model="mock-1").run(text)
    assert result.coverage.status == "matched"
    assert len(provider.calls) == 1


async def test_missing_focus_requests_one_observable_initial_state_not_a_manual_click() -> None:
    first = response(ORDER, CLEAR, TRIM, BLANK)
    provider = Script(first, response(FOCUS))
    result = await PrdGenerator(provider, model="mock-1").run(FORM)
    assert result.coverage.status == "matched"
    assert len(provider.calls) == 2
    assert provider.calls[0].messages[1].content == FORM
    follow_up = provider.calls[1].messages[1].content
    assert "document.activeElement" in follow_up
    assert "打开或重新加载" in follow_up
    assert "点击" in follow_up and "仅" in follow_up
    assert "[initial_focus]" in follow_up and "[append_order]" not in follow_up
    assert "[trim]" not in follow_up and "[clear_input]" not in follow_up
    assert "[whitespace_only]" not in follow_up
    assert [d.steps[0].expected for d in result.drafts] == [
        ORDER[1],
        CLEAR[1],
        TRIM[1],
        BLANK[1],
        FOCUS[1],
    ]
    manual = Script(first, response(("打开页面并点击输入框", "输入框获得焦点")))
    rejected = await PrdGenerator(manual, model="mock-1").run(FORM)
    assert rejected.coverage.status == "incomplete"
    assert rejected.coverage.missing == ["initial_focus"]


@pytest.mark.parametrize(
    ("wrong", "key"),
    [
        (("打开页面后手动聚焦输入框", "输入框自动获得焦点"), "initial_focus"),
        (("打开页面后将焦点移到输入框", "输入框获得焦点"), "initial_focus"),
        (("Open page and focus the input", "The input is focused"), "initial_focus"),
        ((BLANK[0], "A new todo is created with no error message."), "whitespace_only"),
        ((BLANK[0], "No new warnings appear."), "whitespace_only"),
        ((BLANK[0], "新增一个待办但提示无变化"), "whitespace_only"),
        ((BLANK[0], "The error message remains unchanged."), "whitespace_only"),
    ],
)
async def test_wrong_focus_or_unrelated_negation_keeps_only_valid_drafts(
    wrong: tuple[str, str], key: str
) -> None:
    """手动干预、无报错或无变化的提示均不能证明需求已满足。"""
    original = FOCUS if key == "initial_focus" else BLANK
    valid = [pair for pair in (FOCUS, ORDER, CLEAR, TRIM, BLANK) if pair != original]
    provider = Script(response(*valid, wrong), response(wrong))
    result = await PrdGenerator(provider, model="mock-1").run(FORM)
    assert result.coverage.status == "incomplete"
    assert result.coverage.missing == [key]
    assert len(provider.calls) == 2
    assert [(d.steps[0].action, d.steps[0].expected) for d in result.drafts] == valid


@pytest.mark.parametrize(
    "expected",
    [
        "No new todo is created.",
        "It does not add a new item.",
        "It doesn\u2019t create a task.",
        "A new tag must not be added.",
        "The list length remains unchanged.",
        "列表无变化",
    ],
)
async def test_explicit_no_addition_and_initial_focus_are_valid(expected: str) -> None:
    """与新增、列表长度直接相关的否定句仍可用作证据。"""
    focus = ("Open the page", "The text input is focused")
    provider = Script(response(focus, ORDER, CLEAR, TRIM, (BLANK[0], expected)))
    result = await PrdGenerator(provider, model="mock-1").run(FORM)
    assert result.coverage.status == "matched"
    assert len(provider.calls) == 1
    assert len(result.drafts) == 5
