"""OpenAPI 边界用例增强器（M3-8）。

确定性的 :class:`OpenApiGenerator` 负责契约测试集；这里在其之上加一道
*可选* 的 LLM 处理，用来提议边界 / 模糊 / 负向用例。
它只是增强 —— 从不作强制要求：只有工作区有生效的 LLM 时调用方才会调它，
失败会降级为「仅确定性」，而不是让整次生成失败
（ZERO 优先）。

一次性补全（不是图）：操作列表被喂给
``enrich-openapi-edges`` prompt，返回的 ``{cases:[...]}`` JSON 经
:func:`map_raw_cases` 映射为规范草稿。草稿为 BE_REST / 代理式
（``code=""``，执行时才翻译，M3-10）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from divine_shared.domain.enums import TargetKind

from divine_agent.generators._drafts import map_raw_cases
from divine_agent.graphs._util import (
    GENERATION_MAX_TOKENS,
    TRUNCATED,
    complete_with_prompt,
    parse_json_object,
    truncated_without_cases,
)
from divine_agent.prompts.loader import load

if TYPE_CHECKING:
    from divine_shared.schemas.generator_input import TestCaseDraft

    from divine_agent.providers.base import LLMProvider


@dataclass(frozen=True)
class EnrichUsage:
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


@dataclass
class EnrichResult:
    drafts: list[TestCaseDraft] = field(default_factory=list)
    usage: EnrichUsage | None = None
    error: str | None = None


class OpenApiEnricher:
    """通过 LLM 为一组 OpenAPI 操作提议额外边界用例。"""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        model: str,
        prompt_version: str = "v1",
        prompt_override: str | None = None,
    ) -> None:
        self._provider = provider
        self._model = model
        self._prompt_version = prompt_version
        # M5-3：解析后的按工作区 fork 内容；None 表示用文件默认值。
        self._prompt_override = prompt_override

    async def enrich(
        self, op_summaries: list[str], *, seed: int | None = None, max_cases: int = 20
    ) -> EnrichResult:
        """为 ``op_summaries`` 返回边界用例草稿（空列表表示没有用例）。"""
        if not op_summaries:
            return EnrichResult(usage=EnrichUsage(model=self._model))

        template = self._prompt_override or load("enrich-openapi-edges", self._prompt_version)
        system = template.replace("{operations}", "\n".join(op_summaries))
        result = await complete_with_prompt(
            self._provider,
            model=self._model,
            system=system,
            user="Propose the edge cases now.",
            seed=seed,
            max_tokens=GENERATION_MAX_TOKENS,
        )
        usage = EnrichUsage(
            model=self._model,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            cost_usd=result.cost_usd,
        )
        if truncated_without_cases(result):
            return EnrichResult(error=TRUNCATED, usage=usage)
        obj = parse_json_object(result.content)
        raws = obj.get("cases", [])
        drafts = map_raw_cases(
            raws if isinstance(raws, list) else [],
            target_kind=TargetKind.BE_REST,
            mcp_provider="api-http-mcp",
            strategy="openapi-llm-edge",
            case_kind="llm_edge",
            tags=["ai-generated", "edge-case"],
            max_cases=max_cases,
        )
        return EnrichResult(drafts=drafts, usage=usage)
