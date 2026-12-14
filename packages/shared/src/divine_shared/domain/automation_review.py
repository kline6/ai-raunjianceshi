"""生成式自动化代码的确定性复核门禁状态机。

阶段 2b。Divine 相对「运行时用 LLM 翻译步骤」这种易抖做法
的优势在于：生成/翻译出的自动化代码在执行器真正运行之前，
已被 **钉住并经人工复核**：

    （未配置自动化）--translate--> draft --approve--> approved
                                     ^                    |
                                     +----re-translate----+   (任何编辑都会重新起草)
                                     +----reject----------+

这里强制的规则（纯函数、无 I/O —— 既可单测，也可从 API
服务 与 执行器两侧调用）：

* 生成或（重新）翻译自动化代码 **总是** 落到 ``draft`` ——
  即使该用例此前是 ``approved`` —— 因为被复核的产物
  变了，必须重新复核。这正是让执行保持确定性的原因。
* 只有 ``draft`` 可以被批准（批准 ``approved`` 是空操作；批准
  ``None`` 是错误 —— 没有可批准的东西）。
* 执行器 **必须** 以 :func:`is_runnable` 门禁 —— 自动化仅在
  ``approved`` 时运行。``draft``/``None`` 永不自动运行。
"""

from __future__ import annotations

from enum import StrEnum

__all__ = [
    "AutomationReviewError",
    "AutomationStatus",
    "approve",
    "is_runnable",
    "normalize",
    "on_translated",
    "reject",
]


class AutomationStatus(StrEnum):
    """测试用例 ``automation_code`` 的复核状态。

    ``None``（缺省）是隐含的「尚无自动化」状态，在调用点
    处理 —— 它有意 **不** 是本枚举的成员。
    """

    DRAFT = "draft"
    APPROVED = "approved"


class AutomationReviewError(ValueError):
    """在非法的复核状态转换时抛出（例如批准空值）。"""


def normalize(status: str | None) -> AutomationStatus | None:
    """把存储的字符串强制转换为 :class:`AutomationStatus`（或 ``None``）。

    未知/空值归一化为 ``None``，使损坏的列永远不会
    被误认为 ``approved``（fail-closed）。
    """
    if status is None:
        return None
    value = status.strip().lower()
    if value in (AutomationStatus.DRAFT, AutomationStatus.APPROVED):
        return AutomationStatus(value)
    return None


def is_runnable(status: str | None) -> bool:
    """仅当确定性执行器可以运行钉住的代码时为真。"""
    return normalize(status) is AutomationStatus.APPROVED


def on_translated(_previous: str | None = None) -> AutomationStatus:
    """（重新）生成/翻译代码之后的状态 —— 总是回到 ``draft``。

    只为调用点的对称性/可读性接收上一个状态；结果是无条件的，
    因为被改动的产物必须重新复核。
    """
    return AutomationStatus.DRAFT


def approve(previous: str | None) -> AutomationStatus:
    """批准钉住的草稿代码。对已批准的用例是幂等的。

    没有可批准的东西时抛 :class:`AutomationReviewError`
    （``previous`` 为 ``None`` —— 不存在自动化）。
    """
    current = normalize(previous)
    if current is None:
        raise AutomationReviewError("cannot approve a case with no automation code")
    return AutomationStatus.APPROVED


def reject(previous: str | None) -> AutomationStatus:
    """把已批准/草稿代码退回 ``draft`` 重做。

    没有可拒绝的东西时抛 :class:`AutomationReviewError`。
    """
    current = normalize(previous)
    if current is None:
        raise AutomationReviewError("cannot reject a case with no automation code")
    return AutomationStatus.DRAFT
