"""后端各包共享的文本工具。

测试用例的规范 slug → title 推导（docs/DATA_MODEL.md §3.4）：
``test_cases.title`` 是人类可读的展示标题，``test_cases.slug``
是技术键（自动化函数名、发布匹配键）。发布方
**应当** 同时发送两者；这些工具是服务端兜底，使只带技术 ``name``
的载荷仍能以可读标题落库 —— 前端
永远不必做人性化。
"""

from __future__ import annotations

import re

# 单独出现时全大写读起来更好的词元。与
# 前端 apps/web/src/lib/test-case-format.ts 里的清单保持一致。
_ACRONYMS = frozenset({"api", "url", "id", "ui", "ux", "http", "sql", "ok", "sso", "mcp"})

_SEPARATORS = re.compile(r"[-_]+")
_WHITESPACE = re.compile(r"\s+")


def looks_like_slug(value: str) -> bool:
    """当 ``value`` 是技术键（含 ``_``/``-``，且无空格）时为真。"""
    v = value.strip()
    if not v or _WHITESPACE.search(v):
        return False
    return "_" in v or "-" in v


def humanize_slug(value: str) -> str:
    """``successful_login_opens_the_dashboard`` → ``Successful login opens the dashboard``。

    句首大写（只有第一个词大写）—— 这些 slug 是完整
    句子，用标题式大写会读起来不自然。已知缩写保持大写。
    """
    words = [w for w in _WHITESPACE.split(_SEPARATORS.sub(" ", value).strip()) if w]
    if not words:
        return value.strip()
    out: list[str] = []
    for i, word in enumerate(words):
        lower = word.lower()
        if lower in _ACRONYMS:
            out.append(lower.upper())
        elif i == 0:
            out.append(word[:1].upper() + word[1:].lower())
        else:
            out.append(lower)
    return " ".join(out)


def derive_title(name: str) -> str:
    """为载荷只带技术名的用例推导展示标题。"""
    return humanize_slug(name) if looks_like_slug(name) else name


def derive_slug(name: str) -> str | None:
    """从遗留 ``name`` 取技术键 —— 仅当它确实是技术键时。"""
    return name.strip() if looks_like_slug(name) else None
