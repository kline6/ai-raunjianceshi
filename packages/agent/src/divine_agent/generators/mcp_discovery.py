"""MCP 工具发现生成器（M3-9）。

给定某个已注册 MCP 服务商的持久化工具目录（即
M2-7/M2-8 注册/发现时抓到的 ``tools/list`` 结果），LLM
会探索这些工具并给出契约测试用例（正常路径 + 每个工具的负向 /
边界用例）。草稿路由到该服务商本身（``mcp_provider`` =
服务商名），并带上它的 ``target_kind``；步骤是代理式的
（``code=""``，执行时才翻译，M3-10）。

一次性补全（不是图）。纯编排 + 映射；服务商解析、
``AgentSession`` 持久化与 SSE 流式输出由调用方负责。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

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
    from divine_shared.domain.enums import TargetKind
    from divine_shared.schemas.generator_input import TestCaseDraft

    from divine_agent.providers.base import LLMProvider


@dataclass(frozen=True)
class McpDiscoveryUsage:
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


@dataclass
class McpDiscoveryResult:
    drafts: list[TestCaseDraft] = field(default_factory=list)
    usage: McpDiscoveryUsage | None = None
    error: str | None = None


def _format_tools(tools: list[dict[str, object]]) -> list[str]:
    """把目录中的每个工具渲染为 ``name — description (args: a, b)``。"""
    lines: list[str] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or "").strip()
        if not name:
            continue
        description = str(tool.get("description") or "").strip()
        schema = tool.get("input_schema")
        if not isinstance(schema, dict):
            schema = tool.get("argSchema") if isinstance(tool.get("argSchema"), dict) else {}
        props = schema.get("properties") if isinstance(schema, dict) else None
        arg_names = list(props.keys()) if isinstance(props, dict) else []
        suffix = f" (args: {', '.join(arg_names)})" if arg_names else ""
        lines.append(f"{name} — {description}{suffix}".rstrip())
    return lines


class McpDiscoveryGenerator:
    """在 MCP 工具目录上驱动 LLM —— 产出契约类 :class:`TestCaseDraft`。"""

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
        tools: list[dict[str, object]],
        *,
        target_kind: TargetKind,
        mcp_provider_name: str,
        seed: int | None = None,
        max_cases: int = 20,
    ) -> McpDiscoveryResult:
        """为 ``tools`` 提议用例。目录为空时返回 ``EMPTY_CATALOG`` 错误。"""
        tool_lines = _format_tools(tools)
        if not tool_lines:
            return McpDiscoveryResult(error="EMPTY_CATALOG")

        template = self._prompt_override or load("discover-mcp-cases", self._prompt_version)
        system = template.replace("{tools}", "\n".join(tool_lines))
        result = await complete_with_prompt(
            self._provider,
            model=self._model,
            system=system,
            user="Propose the test cases now.",
            seed=seed,
            max_tokens=GENERATION_MAX_TOKENS,
        )
        usage = McpDiscoveryUsage(
            model=self._model,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            cost_usd=result.cost_usd,
        )
        if truncated_without_cases(result):
            return McpDiscoveryResult(error=TRUNCATED, usage=usage)
        obj = parse_json_object(result.content)
        raws = obj.get("cases", [])
        drafts = map_raw_cases(
            raws if isinstance(raws, list) else [],
            target_kind=target_kind,
            mcp_provider=mcp_provider_name,
            strategy="mcp-discovery",
            case_kind="mcp_discovery",
            tags=["ai-generated", "mcp-discovery"],
            max_cases=max_cases,
        )
        return McpDiscoveryResult(drafts=drafts, usage=usage)
