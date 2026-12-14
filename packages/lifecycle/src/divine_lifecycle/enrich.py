"""LLM 增强 —— 在确定性计划之上追加边界用例建议。

对 ZERO 安全且是增量式的：不做增强时，计划与确定性基线逐字节相同。启用内置的
确定性 **mock** 后，会多出打了 ``llm`` 标签的边界用例（校验 / 边界 / 认证反向），
每一条仍可追溯到 `source_ref`。

LLM 提供方按工作区在 Web UI 中配置（不走环境变量）。消费该配置的真实提供方桥
稍后接入；在此之前增强使用确定性 mock，因此生命周期始终只用标准库，运行也从不
硬依赖某个密钥。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from divine_lifecycle.models import CodeSummary, Mode, PlanCase, PlanStep, Priority

if TYPE_CHECKING:
    from divine_lifecycle.config import Config


@dataclass(frozen=True)
class EdgeSuggestion:
    archetype: str
    title: str
    description: str
    category: str
    priority: Priority
    source_ref: str
    steps: list[tuple[str, str]]


class LlmClient(Protocol):
    def propose_edge_cases(
        self, summary: CodeSummary, existing_titles: set[str]
    ) -> list[EdgeSuggestion]: ...


class MockLlmClient:
    """确定性的替身。相同输入 → 相同建议（无随机性）。"""

    def propose_edge_cases(
        self, summary: CodeSummary, existing_titles: set[str]
    ) -> list[EdgeSuggestion]:
        out: list[EdgeSuggestion] = []
        if summary.mode is Mode.BACKEND:
            for ep in summary.endpoints:
                if (
                    ep.method == "POST"
                    and ":" not in ep.path
                    and ep.path.rstrip("/").split("/")[-1] not in {"login"}
                ):
                    res = [p for p in ep.path.strip("/").split("/") if p and p != "api"][-1]
                    title = f"post_{res}_with_missing_required_field_returns_validation_error"
                    if title in existing_titles:
                        continue
                    out.append(
                        EdgeSuggestion(
                            archetype="validation",
                            title=title,
                            description=f"POST {ep.path} with a missing required field is rejected (4xx).",
                            category=res.title(),
                            priority=Priority.MEDIUM,
                            source_ref=f"{ep.method} {ep.path}",
                            steps=[
                                ("action", "Log in to obtain a token"),
                                (
                                    "action",
                                    f"Send authenticated POST {ep.path} with an incomplete payload",
                                ),
                                ("assertion", "Expect HTTP 400/422 (validation error)"),
                            ],
                        )
                    )
        return out


def resolve_client(config: Config) -> LlmClient | None:
    """None → 不增强（确定性基线）。

    设置 ``config.enrich`` 时优先用真实桥：Divine 服务器的
    ``/llm/complete`` 代理（使用工作区 LLM 配置，密钥留在服务端；见
    :mod:`divine_lifecycle.llm_bridge`）。没有 API url/key 时，确定性的
    :class:`MockLlmClient` 让运行不依赖任何密钥。
    """
    if not config.enrich:
        return None
    from divine_lifecycle.llm_bridge import resolve_llm

    remote = resolve_llm(config)
    if remote is not None:
        return remote
    return MockLlmClient()


def enrich_plan(
    summary: CodeSummary, cases: list[PlanCase], config: Config, client: LlmClient | None
) -> list[PlanCase]:
    """返回用例以及 LLM 建议的边界用例（标记为 ``llm``）。

    幂等：标题已存在的建议会被跳过，因此重复运行不会产生重复项。当
    ``client is None`` 时原样返回输入列表。
    """
    if client is None:
        return cases
    existing = {c.title for c in cases}
    next_n = _max_tc(cases)
    enriched = list(cases)
    for sug in client.propose_edge_cases(summary, existing):
        if sug.title in existing:
            continue
        next_n += 1
        enriched.append(
            PlanCase(
                id=f"TC{next_n:03d}",
                title=sug.title,
                description=sug.description,
                category=sug.category,
                priority=sug.priority,
                source_ref=sug.source_ref,
                steps=[PlanStep(type=t, description=d) for t, d in sug.steps],
                tags=["llm"],
            )
        )
        existing.add(sug.title)
    return enriched


def _max_tc(cases: list[PlanCase]) -> int:
    best = 0
    for c in cases:
        if c.id.startswith("TC") and c.id[2:].isdigit():
            best = max(best, int(c.id[2:]))
    return best


__all__ = ["EdgeSuggestion", "LlmClient", "MockLlmClient", "enrich_plan", "resolve_client"]
