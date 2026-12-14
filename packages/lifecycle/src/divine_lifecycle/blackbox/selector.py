"""通用选择器策略 —— 对元素的定位方式排序。

优先级（docs/BLACKBOX_UI_TESTING.md）：
1. data-testid / data-cy / data-test
2. ARIA role + 可访问名称
3. 关联的 label 文本
4. placeholder
5. 输入框 type / name / autocomplete
6. 按钮文本 / 链接文本
7. 稳定 CSS 路径兜底
8. 仅在确实别无他法时才用 XPath（我们是从 CSS 路径合成出来的，
   所以实际上第 7 档总是先命中）

输出是一个 **Playwright（python, async）定位器表达式字符串**，生成的测试会
原样内嵌，例如 ``page.get_by_label("Email")``。因此旧的 divine-example testid
约定只是第 1 档 —— 从不是硬性要求。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from divine_lifecycle.blackbox.models import ElementInfo

_IMPLICIT_ROLE = {
    "button": "button",
    "a": "link",
    "select": "combobox",
    "textarea": "textbox",
}


def _q(value: str) -> str:
    """转义 python 双引号字符串字面量。"""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _role_of(el: ElementInfo) -> str:
    if el.role:
        return el.role
    if el.tag == "input":
        t = el.input_type.lower()
        if t in ("submit", "button"):
            return "button"
        if t == "checkbox":
            return "checkbox"
        if t == "radio":
            return "radio"
        return "textbox"
    return _IMPLICIT_ROLE.get(el.tag, "")


def _accessible_name(el: ElementInfo) -> str:
    return el.aria_label or el.label or el.text.strip() or el.tooltip.strip()


def build_locator(el: ElementInfo, *, ignore_testids: bool = False) -> str:
    """按上述策略为 ``el`` 选出最佳定位器表达式。"""
    scope = f'page.frame_locator("{_q(el.frame_selector)}").' if el.frame_selector else "page."
    # 1 — test 属性
    if el.testid and not ignore_testids:
        if el.testid_attr in ("", "data-testid"):
            return f'{scope}get_by_test_id("{_q(el.testid)}")'
        return f"{scope}locator('[{el.testid_attr}=\"{_q(el.testid)}\"]')"
    # 2 — role + 可访问名称
    role = _role_of(el)
    name = _accessible_name(el)
    if role in ("button", "link", "checkbox", "radio", "combobox") and name:
        return f'{scope}get_by_role("{role}", name="{_q(name)}").first'
    # 3 — 标签
    if el.label:
        return f'{scope}get_by_label("{_q(el.label)}").first'
    # 4 — 占位符
    if el.placeholder:
        return f'{scope}get_by_placeholder("{_q(el.placeholder)}").first'
    # 5 — 输入框 name / type / autocomplete
    if el.tag in ("input", "textarea", "select"):
        if el.name:
            return f"{scope}locator('{el.tag}[name=\"{_q(el.name)}\"]').first"
        if el.autocomplete:
            return f"{scope}locator('{el.tag}[autocomplete=\"{_q(el.autocomplete)}\"]').first"
        if el.input_type:
            return f"{scope}locator('input[type=\"{_q(el.input_type)}\"]').first"
    # 6 — 可见文本（按钮 / 链接）
    if el.text.strip():
        if role:
            return f'{scope}get_by_role("{role}", name="{_q(el.text.strip())}").first'
        return f'{scope}get_by_text("{_q(el.text.strip())}", exact=False).first'
    # 5b — dom id（较稳定，排在裸 CSS 之前）
    if el.dom_id:
        return f'{scope}locator("#{_q(el.dom_id)}")'
    # 7 — 稳定 CSS 路径
    if el.css:
        return f'{scope}locator("{_q(el.css)}").first'
    # 8 — XPath，绝对的最后手段
    return f'{scope}locator("xpath=//{el.tag or "*"}").first'


def describe(el: ElementInfo) -> str:
    """供报告/步骤描述使用的简短人类可读标签。"""
    return (
        el.label
        or el.aria_label
        or el.placeholder
        or el.text.strip()
        or el.tooltip.strip()
        or el.icon_hint.strip()
        or el.name
        or el.testid
        or el.dom_id
        or f"<{el.tag}>"
    )[:60]
