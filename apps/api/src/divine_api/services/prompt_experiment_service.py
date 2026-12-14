"""提示词 A/B 选择（M5-4）。

:func:`choose_variant` 是一个纯函数、确定性、保比例的选型器——
它提供当前低于其目标曝光份额的变体，因此在
多次调用后 B:A 比例收敛到 ``split_pct``，且完全不用随机数（使执行
可复现）。解析器调用它、记录一次曝光，并返回
所选变体的内容。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from divine_db.models.prompt_experiment import PromptExperiment

Variant = Literal["A", "B"]


def choose_variant(a_impressions: int, b_impressions: int, split_pct: int) -> Variant:
    """返回 ``"A"`` 或 ``"B"``，并让 B 的份额保持在 ``split_pct`` 百分比附近。"""
    if split_pct <= 0:
        return "A"
    if split_pct >= 100:
        return "B"
    total = a_impressions + b_impressions
    # 当 B 低于其目标曝光份额时提供 B。
    if b_impressions * 100 < split_pct * total:
        return "B"
    return "A"


def variant_override_id(experiment: PromptExperiment, variant: Variant) -> str | None:
    """支撑 ``variant`` 的覆盖 id（``None`` 表示文件默认）。"""
    return experiment.variant_a_override_id if variant == "A" else experiment.variant_b_override_id
