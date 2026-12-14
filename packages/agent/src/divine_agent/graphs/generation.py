"""GENERATION 模式图（M3-4，docs/AI_AGENT.md §4.1）。

classify_input → draft_cases（LLM）→ parse_drafts → END。

从自由文本 / PRD 产出 DRAFT 测试用例。持久化 + SSE 推送
是 API 层的事；本图把解析后的草稿放在 state 里返回，由调用方
流式推送 + 存储。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from pydantic import BaseModel, ValidationError

from divine_agent.graphs._util import (
    GENERATION_MAX_TOKENS,
    TRUNCATED,
    complete_with_prompt,
    parse_json_object,
    truncated_without_cases,
)
from divine_agent.prompts.loader import PRD_PROMPT_VERSION, load

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph

    from divine_agent.providers.base import LLMProvider


class _Step(BaseModel):
    action: str
    expected: str = ""


class _Case(BaseModel):
    title: str
    description: str = ""
    priority: str = "P2"
    steps: list[_Step]


class _Response(BaseModel):
    cases: list[_Case]


class GenerationState(TypedDict, total=False):
    workspace_id: str
    input_text: str
    model: str
    seed: int | None
    raw_output: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    draft_cases: list[dict[str, object]]
    error: str | None
    error_path: str


def build_generation_graph(
    provider: LLMProvider,
    *,
    prompt_version: str = PRD_PROMPT_VERSION,
    prompt_override: str | None = None,
) -> CompiledStateGraph[GenerationState]:
    """编译绑定到 ``provider`` 的 GENERATION 图。

    ``prompt_override``（M5-3）注入解析后的按工作区 prompt 分叉；为
    ``None`` 时照旧加载文件默认的 ``generate-from-prd``。
    """
    from langgraph.graph import END, START, StateGraph

    system_prompt = prompt_override or load("generate-from-prd", prompt_version)

    async def classify_input(state: GenerationState) -> GenerationState:
        text = state.get("input_text", "").strip()
        return {"error": None if text else "EMPTY_INPUT"}

    async def draft_cases(state: GenerationState) -> GenerationState:
        if state.get("error"):
            return {"raw_output": ""}
        result = await complete_with_prompt(
            provider,
            model=state.get("model", "default"),
            system=system_prompt,
            user=state["input_text"],
            seed=state.get("seed"),
            max_tokens=GENERATION_MAX_TOKENS,
        )
        truncated = truncated_without_cases(result)
        return {
            "raw_output": "" if truncated else result.content,
            "error": TRUNCATED if truncated else None,
            "tokens_in": result.tokens_in,
            "tokens_out": result.tokens_out,
            "cost_usd": result.cost_usd,
        }

    async def parse_drafts(state: GenerationState) -> GenerationState:
        if state.get("error"):
            return {"draft_cases": []}
        obj = parse_json_object(state.get("raw_output", ""))
        if not obj:
            return {"draft_cases": [], "error": "INVALID_MODEL_RESPONSE"}
        try:
            response = _Response.model_validate(obj, strict=True)
        except ValidationError as exc:
            # Only expose schema paths, never raw provider output.
            location = exc.errors(include_input=False)[0]["loc"]
            path = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in location)
            return {"draft_cases": [], "error": "INVALID_CASE_FIELD", "error_path": path.lstrip(".")}
        return {"draft_cases": [case.model_dump() for case in response.cases]}

    graph: StateGraph[GenerationState] = StateGraph(GenerationState)
    graph.add_node("classify_input", classify_input)
    graph.add_node("draft_cases", draft_cases)
    graph.add_node("parse_drafts", parse_drafts)
    graph.add_edge(START, "classify_input")
    graph.add_edge("classify_input", "draft_cases")
    graph.add_edge("draft_cases", "parse_drafts")
    graph.add_edge("parse_drafts", END)
    return graph.compile()
