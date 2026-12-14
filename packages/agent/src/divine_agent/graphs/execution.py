"""EXECUTION 模式图（M3-4，docs/AI_AGENT.md §4.4）。

对每个步骤：带可执行 ``code`` 的步骤确定性地运行；只有
``action`` 的步骤通过绑定的 LLM 翻译成一次 MCP 工具调用。该
图只用来自已就绪工作区 LLM 的服务商构建，因此这里没有
无 LLM 分支：就绪状态在进图之前就已强制（``LLM_NOT_READY``）。

本图只做*归类 + 翻译* —— 真正的 MCP 派发
是执行器的事（M1c / M3-10）。它把逐步骤的计划放在 state 里返回。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from divine_agent.graphs._util import complete_with_prompt, parse_json_object
from divine_agent.prompts.loader import load

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph

    from divine_agent.providers.base import LLMProvider

# 步骤形如 {"action": str, "code": str|None, "mcp_provider": str|None}。
Step = dict[str, object]
StepPlan = dict[str, object]


class ExecutionState(TypedDict, total=False):
    case_id: str
    steps: list[Step]
    model: str
    seed: int | None
    plans: list[StepPlan]


def _has_code(step: Step) -> bool:
    code = step.get("code")
    return isinstance(code, str) and bool(code.strip())


async def translate_single_step(
    provider: LLMProvider,
    *,
    model: str,
    action: str,
    seed: int | None = None,
    prompt_version: str = "v1",
) -> dict[str, object] | None:
    """把一句散文 ``action`` 翻译成步骤的 ``code`` 信封（M3-10）。

    返回 ``{"tool": str, "arguments": dict}``，供执行器直接做 MCP
    派发；若模型无法把该动作表达成单次工具调用（``tool`` 为 null/缺失）
    则返回 ``None``。工作区 LLM 就绪后，执行器在执行时刻
    用它处理代理式（无 code）步骤。
    """
    system_prompt = load("translate-step", prompt_version)
    result = await complete_with_prompt(
        provider, model=model, system=system_prompt, user=action, seed=seed
    )
    translated = parse_json_object(result.content)
    tool = translated.get("tool")
    if not isinstance(tool, str) or not tool.strip():
        return None
    arguments = translated.get("arguments", {})
    return {"tool": tool, "arguments": arguments if isinstance(arguments, dict) else {}}


def build_execution_graph(
    provider: LLMProvider, *, prompt_version: str = "v1"
) -> CompiledStateGraph[ExecutionState]:
    """编译绑定到 ``provider`` 的 EXECUTION 图。"""
    from langgraph.graph import END, START, StateGraph

    system_prompt = load("translate-step", prompt_version)

    async def plan_steps(state: ExecutionState) -> ExecutionState:
        plans: list[StepPlan] = []
        for idx, step in enumerate(state.get("steps", [])):
            if _has_code(step):
                plans.append({"index": idx, "mode": "deterministic", "code": step.get("code")})
                continue
            result = await complete_with_prompt(
                provider,
                model=state.get("model", "default"),
                system=system_prompt,
                user=str(step.get("action", "")),
                seed=state.get("seed"),
            )
            translated = parse_json_object(result.content)
            plans.append(
                {
                    "index": idx,
                    "mode": "agentic_translated",
                    "mcp_provider": step.get("mcp_provider"),
                    "tool": translated.get("tool"),
                    "arguments": translated.get("arguments", {}),
                }
            )
        return {"plans": plans}

    graph: StateGraph[ExecutionState] = StateGraph(ExecutionState)
    graph.add_node("plan_steps", plan_steps)
    graph.add_edge(START, "plan_steps")
    graph.add_edge("plan_steps", END)
    return graph.compile()
