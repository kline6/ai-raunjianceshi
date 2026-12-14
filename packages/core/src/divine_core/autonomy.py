"""自主度解析器（M3-15 / M3-16，docs/AUTONOMY.md §3、§5）。

自主度与能力层级正交：层级决定*存在*什么，自主度级别 +
按功能覆盖决定代理在没有人类时能做多少事。本模块拥有权威的
覆盖键集合，以及「级别→生效值」的解析
（``effective(key) = override.get(key, default_for_level(key))``）。

这里的布尔值是门禁逻辑消费的机器可读契约；更丰富的 §3 矩阵（枚举值，
例如 ``exec_agentic_step = "confirm"``）是由同一批级别
推导出的 UI 呈现问题。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from divine_core.capabilities import AutonomyLevel

# 管理员可在某级别内翻转的权威覆盖键（AUTONOMY.md §5）。
# ``auto_pr_fix`` 属 v2.x（即使在 ``auto`` 也要显式开启）；保留在这里，使该键
# 今天就能通过校验，开关可以渲染为禁用态。
KNOWN_OVERRIDE_KEYS: frozenset[str] = frozenset(
    {
        "gen_finalize_p2p3",
        "gen_dedupe_auto_merge",
        "exec_agentic_no_prompt",
        "exec_self_heal_enabled",
        "diagnose_auto_categorize",
        "defect_auto_file",
        "defect_close_flaky",
        "flaky_auto_rerun",
        "code_export_on_failure",
        "auto_pr_fix",
    }
)

# 每个覆盖键的按级别默认值（AUTONOMY.md §3 矩阵，投影为
# 布尔值）。``manual`` 全关；更高级别逐步打开这些行为。安全
# 护栏（AUTONOMY.md §9）另行强制，且始终优先。
_LEVEL_DEFAULTS: dict[AutonomyLevel, dict[str, bool]] = {
    AutonomyLevel.MANUAL: dict.fromkeys(KNOWN_OVERRIDE_KEYS, False),
    AutonomyLevel.ASSIST: {
        **dict.fromkeys(KNOWN_OVERRIDE_KEYS, False),
        "defect_auto_file": True,  # AI 提出，人工修改严重级别
    },
    AutonomyLevel.SEMI_AUTO: {
        **dict.fromkeys(KNOWN_OVERRIDE_KEYS, False),
        "gen_finalize_p2p3": True,
        "exec_agentic_no_prompt": True,
        "diagnose_auto_categorize": True,
        "defect_auto_file": True,
        "flaky_auto_rerun": True,
    },
    AutonomyLevel.AUTO: {
        **dict.fromkeys(KNOWN_OVERRIDE_KEYS, True),
        "auto_pr_fix": False,  # 即使在 auto 下也需显式开启（v2.x）
    },
}


class UnknownOverrideKeyError(ValueError):
    """覆盖映射里含有 :data:`KNOWN_OVERRIDE_KEYS` 之外的键。"""

    def __init__(self, key: str) -> None:
        super().__init__(f"unknown autonomy override key: {key!r}")
        self.key = key


class AutonomyConfig(BaseModel):
    """工作区的自主度旋钮：一个级别 + 按功能的覆盖开关。"""

    level: AutonomyLevel
    overrides: dict[str, bool] = Field(default_factory=dict)


def validate_overrides(overrides: dict[str, bool]) -> None:
    """对任何不在集合内的键抛 :class:`UnknownOverrideKeyError`。"""
    for key in overrides:
        if key not in KNOWN_OVERRIDE_KEYS:
            raise UnknownOverrideKeyError(key)


def level_defaults(level: AutonomyLevel) -> dict[str, bool]:
    """返回 ``level`` 的默认覆盖开关副本。"""
    return dict(_LEVEL_DEFAULTS[level])


def compute_effective(config: AutonomyConfig) -> dict[str, bool]:
    """解析每个已知键的生效开关（覆盖优先于级别）。"""
    effective = level_defaults(config.level)
    for key, value in config.overrides.items():
        if key in KNOWN_OVERRIDE_KEYS:
            effective[key] = value
    return effective


def is_enabled(config: AutonomyConfig, key: str) -> bool:
    """解析单个键：``override.get(key, default_for_level(key))``。"""
    if key in config.overrides:
        return config.overrides[key]
    return _LEVEL_DEFAULTS[config.level].get(key, False)
