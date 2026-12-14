"""共享的「LLM 原始用例 → :class:`TestCaseDraft`」映射（M3-6/M3-8）。

PRD 生成器与 OpenAPI 边界用例增强器都向模型索取同一种
最小结构（``{title, priority, steps:[{action, expected}]}``），并映射为
规范的草稿。步骤不携带任何可执行的 ``code`` —— 它们是 *代理式* 的
（执行时翻译成 MCP 调用，M3-10）。不可用的用例（无标题 /
无可用步骤）会被跳过，而不是抛异常。
"""

from __future__ import annotations

from divine_shared.domain.enums import CaseSource, Priority, TargetKind
from divine_shared.schemas.generator_input import TestCaseDraft, TestStepDraft


def coerce_priority(value: object) -> Priority:
    """把原始优先级值转换为 :class:`Priority`；默认 ``P2``。"""
    try:
        return Priority(str(value).strip().upper())
    except ValueError:
        return Priority.P2


def map_raw_cases(
    raws: list[dict[str, object]],
    *,
    target_kind: TargetKind,
    mcp_provider: str,
    strategy: str,
    case_kind: str,
    tags: list[str],
    source: CaseSource = CaseSource.AI,
    max_cases: int = 20,
) -> list[TestCaseDraft]:
    """把 LLM 原始用例 dict 映射为 TestCaseDraft（代理式步骤，``code=""``）。"""
    drafts: list[TestCaseDraft] = []
    for raw in raws[:max_cases]:
        if not isinstance(raw, dict):
            continue
        draft = _to_draft(
            raw,
            target_kind=target_kind,
            mcp_provider=mcp_provider,
            strategy=strategy,
            case_kind=case_kind,
            tags=tags,
            source=source,
        )
        if draft is not None:
            drafts.append(draft)
    return drafts


def _to_draft(
    raw: dict[str, object],
    *,
    target_kind: TargetKind,
    mcp_provider: str,
    strategy: str,
    case_kind: str,
    tags: list[str],
    source: CaseSource,
) -> TestCaseDraft | None:
    title = str(raw.get("title") or "").strip()
    if not title:
        return None

    steps: list[TestStepDraft] = []
    raw_steps = raw.get("steps")
    if isinstance(raw_steps, list):
        for raw_step in raw_steps:
            if not isinstance(raw_step, dict):
                continue
            action = str(raw_step.get("action") or "").strip()
            if not action:
                continue
            steps.append(
                TestStepDraft(
                    order=len(steps) + 1,
                    action=action,
                    expected=str(raw_step.get("expected") or "").strip(),
                    code="",
                    mcp_provider=mcp_provider,
                    target_kind=target_kind,
                )
            )
    if not steps:
        return None

    return TestCaseDraft(
        name=title[:255],
        description=str(raw.get("description") or "").strip(),
        priority=coerce_priority(raw.get("priority")),
        source=source,
        target_kind=target_kind,
        tags=tags,
        generated_from={"strategy": strategy, "case_kind": case_kind},
        steps=steps,
    )
