"""URL 语义生成器（M3-7）。

给定目标 URL + 一句自然语言意图（「结算流程」），LLM 把该旅程
拆解为 FE_WEB 端到端测试用例（正常 + 边界）。草稿
路由到 ``playwright-mcp``，用代理式步骤（``code=""`` 在执行时
才翻译，M3-10），由执行器驱动浏览器。

这是确定性启发式爬虫（M2-3）的*语义*对等物：
爬虫盲目地 BFS 填表单；这里模型理解意图并
产出符合旅程形态的用例。单次补全（不是图）。纯编排
+ 映射；调用方负责服务商解析、``AgentSession`` 持久化与
SSE 流式推送。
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
class UrlSemanticUsage:
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


@dataclass
class UrlSemanticResult:
    drafts: list[TestCaseDraft] = field(default_factory=list)
    usage: UrlSemanticUsage | None = None
    error: str | None = None


class UrlSemanticGenerator:
    """用 LLM 处理 URL + 意图 → FE_WEB 旅程 :class:`TestCaseDraft`。"""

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

    async def run(
        self,
        url: str,
        intent: str,
        *,
        seed: int | None = None,
        max_cases: int = 20,
    ) -> UrlSemanticResult:
        """为 ``url`` 上的 ``intent`` 提议旅程用例。意图为空 → 报错。"""
        if not intent.strip():
            return UrlSemanticResult(error="EMPTY_INTENT")

        template = self._prompt_override or load("generate-url-semantic", self._prompt_version)
        system = template.replace("{url}", url).replace("{intent}", intent)
        result = await complete_with_prompt(
            self._provider,
            model=self._model,
            system=system,
            user=f"Generate the test cases for: {intent}",
            seed=seed,
            max_tokens=GENERATION_MAX_TOKENS,
        )
        usage = UrlSemanticUsage(
            model=self._model,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            cost_usd=result.cost_usd,
        )
        if truncated_without_cases(result):
            return UrlSemanticResult(error=TRUNCATED, usage=usage)
        obj = parse_json_object(result.content)
        raws = obj.get("cases", [])
        drafts = map_raw_cases(
            raws if isinstance(raws, list) else [],
            target_kind=TargetKind.FE_WEB,
            mcp_provider="playwright-mcp",
            strategy="url-semantic",
            case_kind="url_semantic",
            tags=["ai-generated", "url-semantic"],
            max_cases=max_cases,
        )
        return UrlSemanticResult(drafts=drafts, usage=usage)
