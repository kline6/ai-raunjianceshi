"""PRD 自然语言生成器（M3-6）。

包装 GENERATION LangGraph（:func:`build_generation_graph`）：给定一份 PRD /
用户故事 / 自由文本，LLM 会抽取用户故事并起草正常路径 +
边界/负向测试用例。图返回的是最小草稿（``title`` +
``priority`` + ``steps[action, expected]``）；:func:`map_raw_cases` 把它们映射为
规范 :class:`TestCaseDraft`，由 API 层完全按确定性
生成器的产物的方式持久化。

步骤不携带可执行的 ``code`` —— 它们是 *代理式* 步骤，其 ``action`` 在
执行时才翻译成 MCP 调用（M3-10）。``mcp_provider`` /
``target_kind`` 默认取自请求的 ``default_target_kind``，使生成的
用例在任何翻译之前就已确定性地定好路由。

由 LLM 驱动。调用方负责从已校验工作区生效的
``LLMConfig`` 解析服务商，并负责可复现性/成本持久化
（``AgentSession``）；本模块只做编排 + 映射。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from divine_shared.domain.enums import TargetKind

from divine_agent.generators._drafts import map_raw_cases
from divine_agent.generators.prd_coverage import (
    PrdCoverage,
    collect_evidence,
    criteria_for,
    independent_drafts,
    repair_text,
)
from divine_agent.graphs.generation import build_generation_graph
from divine_agent.prompts.loader import PRD_PROMPT_VERSION
from divine_agent.providers.base import ProviderError

if TYPE_CHECKING:
    from divine_shared.schemas.generator_input import TestCaseDraft

    from divine_agent.providers.base import LLMProvider

# 规范 TargetKind → 内置 MCP 服务商路由（与分类器的
# 逐类型建议一致）。PRD 用例在 M3-10 翻译之前就路由到这里。
_MCP_BY_TARGET: dict[TargetKind, str] = {
    TargetKind.BE_REST: "api-http-mcp",
    TargetKind.BE_GRAPHQL: "graphql-mcp",
    TargetKind.BE_GRPC: "grpc-mcp",
    TargetKind.FE_WEB: "playwright-mcp",
    TargetKind.FE_MOBILE: "appium-mcp",
    TargetKind.DATA: "postgres-mcp",
    TargetKind.INFRA: "kubernetes-mcp",
    TargetKind.CUSTOM: "playwright-mcp",
}


def mcp_for_target_kind(target_kind: TargetKind) -> str:
    """返回 ``target_kind`` 对应的默认内置 MCP 服务商名。"""
    return _MCP_BY_TARGET.get(target_kind, "playwright-mcp")


@dataclass(frozen=True)
class PrdUsage:
    """单次 GENERATION 补全的 token 与成本汇总（M3-5/M3-14）。"""

    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


@dataclass
class PrdResult:
    """一次 PRD 生成的结果：映射后的草稿 + 用量（或错误码）。"""

    drafts: list[TestCaseDraft] = field(default_factory=list)
    usage: PrdUsage | None = None
    error: str | None = None
    error_path: str | None = None
    coverage: PrdCoverage = field(default_factory=PrdCoverage)


class PrdGenerator:
    """驱动 GENERATION 图，并把原始草稿映射为 :class:`TestCaseDraft`。"""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        model: str,
        default_target_kind: TargetKind = TargetKind.CUSTOM,
        prompt_version: str = PRD_PROMPT_VERSION,
        prompt_override: str | None = None,
    ) -> None:
        self._provider = provider
        self._model = model
        self._target_kind = default_target_kind
        self._mcp = mcp_for_target_kind(default_target_kind)
        self._prompt_version = prompt_version
        # M5-3：解析后的按工作区 fork 内容；None 表示用文件默认值。
        self._prompt_override = prompt_override

    async def run(
        self, prd_text: str, *, seed: int | None = None, max_cases: int = 20
    ) -> PrdResult:
        """Generate once; at most one additional batch for independently checked gaps."""
        checks = criteria_for(prd_text)
        # Apply the requested limit after evidence selection. An unusable or
        # duplicate first item must not consume the last available slot.
        candidate_limit = 100 if checks else max_cases
        first = await self._generate(prd_text, seed=seed, max_cases=candidate_limit)
        if not checks:
            return first

        remaining = {item.key: item for item in checks}
        coverage = PrdCoverage(status="incomplete", missing=list(remaining))
        if first.error == "PROVIDER_UNAVAILABLE":
            first.coverage = coverage
            return first

        drafts = collect_evidence(first.drafts, remaining, attempt=1, limit=max_cases)
        usage = first.usage
        room = max_cases - len(drafts)
        if remaining and room > 0:
            coverage.attempts = 2
            repair = await self._generate(
                repair_text(prd_text, list(remaining.values())[:room]),
                seed=seed,
                max_cases=candidate_limit,
            )
            if repair.usage:
                previous = usage or PrdUsage(model=self._model)
                usage = PrdUsage(
                    model=self._model,
                    tokens_in=previous.tokens_in + repair.usage.tokens_in,
                    tokens_out=previous.tokens_out + repair.usage.tokens_out,
                    cost_usd=previous.cost_usd + repair.usage.cost_usd,
                )
            coverage.repair_error = repair.error
            drafts.extend(collect_evidence(repair.drafts, remaining, attempt=2, limit=room))
        elif remaining:
            coverage.repair_error = "CASE_LIMIT"

        if not checks[0].action and len(drafts) < max_cases:
            drafts.extend(independent_drafts(first.drafts)[: max_cases - len(drafts)])
        coverage.matched = [item.key for item in checks if item.key not in remaining]
        coverage.missing = list(remaining)
        if not remaining:
            coverage.status = "matched"
        return PrdResult(drafts=drafts, usage=usage, coverage=coverage)

    async def _generate(self, prd_text: str, *, seed: int | None, max_cases: int) -> PrdResult:
        graph = build_generation_graph(
            self._provider,
            prompt_version=self._prompt_version,
            prompt_override=self._prompt_override,
        )
        try:
            state = await graph.ainvoke(
                {"input_text": prd_text, "model": self._model, "seed": seed}
            )
        except (ProviderError, TimeoutError):
            # Provider diagnostics may contain private request or infrastructure details.
            return PrdResult(error="PROVIDER_UNAVAILABLE")
        usage = PrdUsage(
            model=self._model,
            tokens_in=int(state.get("tokens_in", 0) or 0),
            tokens_out=int(state.get("tokens_out", 0) or 0),
            cost_usd=float(state.get("cost_usd", 0.0) or 0.0),
        )
        if state.get("error"):
            return PrdResult(
                error=state["error"],
                error_path=state.get("error_path"),
                usage=usage if "tokens_in" in state else None,
            )
        raws = state.get("draft_cases", [])
        drafts = map_raw_cases(
            raws if isinstance(raws, list) else [],
            target_kind=self._target_kind,
            mcp_provider=self._mcp,
            strategy="prd-parsing",
            case_kind="prd",
            tags=["ai-generated", "prd"],
            max_cases=max_cases,
        )
        if raws and not drafts:
            return PrdResult(usage=usage, error="NO_USABLE_CASES")
        return PrdResult(drafts=drafts, usage=usage)
