"""项目创建端点使用的内联 slug 生成器（M1d-5）。

按 CLAUDE §2.2「没有 ARCHITECTURE.md 更新就不新增依赖」的要求内联实现
（不引入 ``python-slugify``）。只处理 ASCII 子集——项目
名字段限制 120 字符、slug 列限制 64，因此我们不做
unicode 音译。调用方应把结果当作提示：
服务层仍需在冲突时重试（slug 唯一性由
:class:`UniqueConstraint` 按工作区限定）。
"""

from __future__ import annotations

import re

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_MULTI_HYPHEN = re.compile(r"-{2,}")


def slugify(name: str, *, max_length: int = 64) -> str:
    """返回由 ``name`` 推导出的 kebab-case slug。

    规则：

    * 转小写。
    * 非字母数字的连续片段折叠为单个连字符。
    * 去掉首尾连字符。
    * 截断到 ``max_length``（尽可能在连字符处右裁剪，
      以免留下残缺的片段）。
    * 空输入（或 slug 化后为 ``""`` 的输入）返回 ``"project"``
      作为稳定兜底，使创建端点永远不会遇到空 slug。
    """
    lower = name.strip().lower()
    if not lower:
        return "project"
    hyphenated = _NON_ALNUM.sub("-", lower)
    hyphenated = _MULTI_HYPHEN.sub("-", hyphenated).strip("-")
    if not hyphenated:
        return "project"
    if len(hyphenated) <= max_length:
        return hyphenated
    cut = hyphenated[:max_length]
    # 避免残缺片段（以 ``-`` 结尾）：回退到最后一个连字符处裁剪，
    # 让 slug 结束在真正的词边界上。
    if "-" in cut:
        last = cut.rfind("-")
        if last > 0:
            return cut[:last]
    return cut
