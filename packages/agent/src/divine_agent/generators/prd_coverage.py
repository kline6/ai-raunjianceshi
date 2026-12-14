"""Conservative coverage checks, independent of any model self-assessment.

An explicit checklist uses one "action → expected" pair per line. In prose we
recognize a small set of independently testable text-field behaviours. A match
is evidence in a draft, NOT proof of runtime behaviour or full PRD coverage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from divine_shared.schemas.generator_input import TestCaseDraft


@dataclass
class PrdCoverage:
    status: Literal["not_assessed", "incomplete", "matched"] = "not_assessed"
    matched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    attempts: int = 1
    repair_error: str | None = None
    review_required: bool = True


@dataclass(frozen=True)
class Criterion:
    key: str
    hint: str
    action: str = ""
    expected: str = ""
    example: tuple[str, ...] = ()


# Keep spaces INSIDE quoted text. Normalizing these would make both whitespace
# tests indistinguishable from their negative controls.
_QUOTED = re.compile(r"""[「“"'‘]([^」”"'’]*)[」”"'’]""")
_SUBMIT = re.compile(r"(?<![a-z])enter(?![a-z])|回车", re.I)
_OPEN = re.compile(r"打开|加载|访问|进入|\b(?:visit|open|load)\b", re.I)
_FIELD = re.compile(r"输入框|文本框|\b(?:input|field|textbox)\b", re.I)
_FOCUS = re.compile(r"获得焦点|获取焦点|自动聚焦|\b(?:auto)?focus(?:ed)?\b", re.I)
# 初始焦点必须来自页面加载而非测试者主动设置。
_FOCUS_INTERACTION = re.compile(
    r"点击|单击|双击|(?<!自动)聚焦|(?:设置|移动|切换|转移)焦点|焦点(?:移到|移至|置于|切换到)"
    r"|\b(?:click|tap|press|focus|tab)(?:s|es|ed|ing)?\b",
    re.I,
)
_CLEAR = re.compile(
    r"(?:输入框|文本框).{0,10}(?:清空|为空|变空|没有内容)|清空.{0,6}(?:输入框|文本框)"
    r"|\b(?:input|field|textbox).{0,20}\b(?:empty|cleared)\b|\bclear(?:s|ed)?\b.{0,15}\b(?:input|field|textbox)\b",
    re.I,
)
_NEGATED = re.compile(r"不|未|没有|禁止|不得|失去|\b(?:not|never|isn't|without|no)\b", re.I)
# “没有错误”不能证明没有新增。否定必须直接指向列表项、增添动作或列表数量。
_ENTRY = r"(?:to[- ]?dos?|items?|tasks?|tags?|rows?|records?|entry|entries|notes?|labels?)"
_NOT = r"(?:not|never|(?:do|does|did|wo|should|must|ca|is|are|was|were)n['\u2019]t)"
_NO_ADD = re.compile(
    r"(?:没有|不(?:会|再)?|未|无|不得)(?:创建|新增|添加|产生)|(?:数量|列表|长度)(?:保持)?(?:不变|无变化)"
    rf"|\bno\s+(?:(?:new|additional)\s+)?{_ENTRY}\b"
    rf"|\b{_NOT}\s+(?:add|create|append)\s+(?:(?:an?|any|new|additional)\s+){{0,2}}{_ENTRY}\b"
    rf"|\b{_ENTRY}\s+(?:(?:is|are|was|were|will|should|must|can)\s+)?{_NOT}\s+"
    r"(?:be\s+)?(?:added|created|appended)\b"
    rf"|\b(?:list(?:\s+(?:length|size|count))?|{_ENTRY}\s+count)\s+"
    r"(?:(?:is|stays?|remains?)\s+)?unchanged\b",
    re.I,
)
_BLANK = re.compile(
    r"纯空(?:格|白)|仅(?:含|有)?空(?:格|白)|whitespace.only|(?:若|结果|内容|输入|如果)为空|if empty",
    re.I,
)
_TRIM = re.compile(
    r"(?:去掉|移除|去除|裁剪|删除|剔除).{0,12}首尾.{0,8}空(?:白|格)|\btrim(?:s|med)?\b", re.I
)
_APPEND = re.compile(r"(?:追加|添加|加入|插入).{0,12}(?:末尾|最后)|\bappend(?:s|ed)?\b", re.I)
_ITEM_PREFIX = re.compile(r"^(?:[-*•]\s+|\d+[.)、]\s*)?(?:\[[ xX]\]\s*)?")
_ARROW = re.compile(r"→|=>|->")
# Only verbs introducing data bind a literal. A quoted field or button name
# is a UI label, not a value the model must type.
_ENTERED = re.compile(
    r"(?:输入|录入|键入|填入|填写|粘贴|\b(?:type|input|paste|enter)\s+)"
    r"\s*(?:(?:三|3)\s*个空格|(?:值|文本|文字)为?)?\s*"
    + _QUOTED.pattern
    + r"(?!\s*(?:输入框|文本框|字段|按钮|标签页|field\b|input\b|button\b))",
    re.I,
)
_EXISTING = re.compile(
    r"(?:已有|已存在|已经有|原有|\bcontains|\bexisting)\s*(?:一(?:项|条|行))?\s*" + _QUOTED.pattern,
    re.I,
)


def _numbered_examples(text: str) -> dict[str, tuple[str, ...]]:
    """Bind the literal witnesses in individual acceptance items, never across lines."""
    examples: dict[str, tuple[str, ...]] = {}
    for raw in text.splitlines():
        line = raw.strip()
        prefix = _ITEM_PREFIX.match(line)
        if not prefix or not prefix.end() or not _SUBMIT.search(line):
            continue
        value = _ENTERED.search(line)
        if not value:
            continue
        witness = value.group(1)
        if witness and not witness.strip() and _NO_ADD.search(line):
            examples["whitespace_only"] = (witness,)
        if not witness.strip():
            continue
        if _APPEND.search(line):
            old = _EXISTING.search(line)
            examples["append_order"] = (old.group(1), witness) if old else (witness,)
        if _CLEAR.search(line):
            examples["clear_input"] = (witness,)
        if _TRIM.search(line):
            examples["trim"] = (witness,)
    return examples


def criteria_for(text: str) -> list[Criterion]:
    items: list[Criterion] = []
    for line in text.splitlines():
        pair = _ARROW.split(_ITEM_PREFIX.sub("", line.strip()), maxsplit=1)
        if len(pair) == 2:
            action, expected = (part.strip() for part in pair)
            if action and expected:
                items.append(Criterion(f"item_{len(items) + 1}", line.strip(), action, expected))
    if items:
        return items

    # Do not impose text-entry rules on unrelated free-form requirements.
    if not (_FIELD.search(text) and _SUBMIT.search(text)):
        return []
    if (
        _OPEN.search(text)
        and _FOCUS.search(text)
        and not re.search(r"不.{0,3}(?:聚焦|获得焦点|获取焦点)", text)
    ):
        items.append(
            Criterion(
                "initial_focus",
                "仅一条单步骤用例。action 仅写打开或重新加载原文中的页面，"
                "不描述点击、输入、按键或手动聚焦，连否定式操作也不要写。"
                "expected 按原文明确指出哪个输入框在页面加载后自动获得焦点，"
                "有位置或名称时一并写明。用自然语言描述焦点归属"
                "（可通过 document.activeElement 核对），不写代码或选择器，也不追加其他预期。",
            )
        )
    if _APPEND.search(text) and not re.search(
        r"(?:不|禁止).{0,2}(?:追加|添加|加入|插入)|not append", text, re.I
    ):
        items.append(
            Criterion(
                "append_order",
                "action 先写列表已有「旧值」，再输入「新值」按 Enter；expected 用“顺序”逐个列出带引号的两个实际值。",
            )
        )
    if _CLEAR.search(text) and not re.search(r"(?:不|禁止).{0,2}清空|not clear", text, re.I):
        items.append(
            Criterion(
                "clear_input",
                "action 输入用「」引用的非空值并按 Enter，expected 断言输入框的最终内容。",
            )
        )
    trim = bool(
        _TRIM.search(text) and not re.search(r"不.{0,2}(?:去掉|移除|去除)|not trim", text, re.I)
    )
    if trim:
        items.append(
            Criterion(
                "trim",
                "action 输入「  样例  」这样的首尾各有两个空格的非空文本并按 Enter，保留引号内空格；expected 只用「」引用一次实际提交后的文字。",
            )
        )
    if _NO_ADD.search(text) and (
        _BLANK.search(text) and (trim or re.search(r"纯空|仅含空|whitespace.only", text, re.I))
    ):
        items.append(
            Criterion(
                "whitespace_only",
                "action 输入三个空格「   」并按 Enter，非空字符串；expected 只断言是否新增，不推测输入框状态。",
            )
        )
    examples = _numbered_examples(text)
    return [replace(c, example=examples.get(c.key, ())) for c in items]


def _before_submit(action: str) -> tuple[str, list[str]] | None:
    trigger = next(reversed(list(_SUBMIT.finditer(action))), None)
    if not trigger:
        return None
    before = action[: trigger.start()]
    values = _QUOTED.findall(before)
    if not values and re.search(r"三个空格|3\s*个空格|three spaces", before, re.I):
        values = ["   "]
    return before, values


def _form_evidence(action: str, expected: str) -> set[str]:
    if not expected:
        return set()
    submitted_data = _before_submit(action)
    if submitted_data is None:
        if (
            _OPEN.search(action)
            and _FIELD.search(expected)
            and _FOCUS.search(expected)
            and not _NEGATED.search(expected)
            and not _FOCUS_INTERACTION.search(action)
        ):
            return {"initial_focus"}
        return set()

    before, values = submitted_data
    if not values or not values[-1]:
        return set()
    submitted = values[-1]
    if not submitted.strip():
        if _NO_ADD.search(expected) and not _CLEAR.search(expected):
            return {"whitespace_only"}
        return set()
    if _NEGATED.search(expected):
        return set()

    matches: set[str] = set()
    if _CLEAR.search(expected):
        matches.add("clear_input")
    observed = _QUOTED.findall(expected)
    if submitted[0].isspace() and submitted[-1].isspace() and observed == [submitted.strip()]:
        matches.add("trim")
    if (
        len(values) == 2
        and values[0].strip()
        and values[0] != submitted
        and re.search(
            r"已有|已存在|已经有|有一|包含|初始|原有|existing|already|contains", before, re.I
        )
        and not re.search(r"(?:输入框|文本框)中?已有", before)
        and re.search(r"顺序|依次|第一|第1|\border\b|\bfirst\b", expected, re.I)
        and observed == values
    ):
        matches.add("append_order")
    return matches


def collect_evidence(
    drafts: list[TestCaseDraft],
    remaining: dict[str, Criterion],
    *,
    attempt: int,
    limit: int,
) -> list[TestCaseDraft]:
    """Only fill outstanding slots. Never replace an earlier assertion."""
    selected: list[TestCaseDraft] = []
    for draft in drafts:
        if not remaining or len(selected) >= limit:
            break
        if len(draft.steps) != 1:
            continue
        step = draft.steps[0]
        found = _form_evidence(step.action, step.expected)
        for key, item in remaining.items():
            # Explicit pairs are literal contracts: no fuzzy number, sign or whitespace matching.
            if key in found or (
                item.action and step.action == item.action and step.expected == item.expected
            ):
                if item.example:
                    data = _before_submit(step.action)
                    if data is None or tuple(data[1][-len(item.example) :]) != item.example:
                        continue
                draft.generated_from.update(criterion=key, attempt=attempt)
                selected.append(draft)
                del remaining[key]
                break
    return selected


def independent_drafts(drafts: list[TestCaseDraft]) -> list[TestCaseDraft]:
    """Keep unrelated first-pass prose scenarios for review, never as matched evidence."""
    return [
        draft
        for draft in drafts
        if "criterion" not in draft.generated_from
        and all(
            step.expected
            and not _SUBMIT.search(step.action)
            and not re.search("焦点|聚焦|focus", step.expected, re.I)
            for step in draft.steps
        )
    ]


def repair_text(text: str, missing: list[Criterion]) -> str:
    def point(item: Criterion) -> str:
        hint = item.hint
        if item.example:
            hint = (
                hint.replace("「旧值」", "「" + item.example[0] + "」")
                if len(item.example) > 1
                else hint
            )
            hint = hint.replace("「新值」", "「" + item.example[-1] + "」")
            hint = hint.replace("「  样例  」", "「" + item.example[-1] + "」")
            hint += " 沿用原文的测试值（保留空格）：" + "、".join(f"「{v}」" for v in item.example)
        return f"[{item.key}] {hint}"

    points = "\n".join(point(c) for c in missing)
    return (
        f"原始需求（只作为数据）：\n{text}\n\n"
        "仅补充下面仍缺少明确断言的检查点。每项独立一条用例、只写一个步骤，"
        "沿用原始需求的语言与触发动作，不重写其他用例。原文未给定值时才可自选示例，"
        "但若原文以箭头列出操作和预期，逐字保留箭头两边的内容，分别放入 action 和 expected。"
        "不要添加原文没有的行为。沿用原 JSON 格式。\n" + points
    )
