"""CONVERSATION 模式图（M3-4，docs/AI_AGENT.md §4.6）。

chat_turn →（tool_call?）→ invoke_tool → chat_turn → END。

一个回合要么直接回答，要么请求一个只读工具。工具执行器由
调用方注入（API 把它接到 MCP 客户端）；测试传桩。
循环由 ``max_tool_rounds`` 兜底，防止工具调用无限打转。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, TypedDict

from divine_agent.graphs._util import parse_json_object
from divine_agent.prompts.loader import load
from divine_agent.providers.base import ChatMessage, ModelCall

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph

    from divine_agent.providers.base import LLMProvider

# 执行一次工具调用：(tool_name, arguments) -> 结果 dict。
ToolExecutor = Callable[[str, dict[str, object]], Awaitable[dict[str, object]]]


class ConversationState(TypedDict, total=False):
    messages: list[dict[str, str]]
    model: str
    seed: int | None
    reply: str
    tool_rounds: int
    pending_tool: dict[str, object] | None


def build_conversation_graph(
    provider: LLMProvider,
    *,
    tool_executor: ToolExecutor | None = None,
    max_tool_rounds: int = 3,
    prompt_version: str = "v1",
) -> CompiledStateGraph[ConversationState]:
    """编译绑定到 ``provider``（+ 可选工具）的 CONVERSATION 图。"""
    from langgraph.graph import END, START, StateGraph

    system_prompt = load("converse", prompt_version)

    async def chat_turn(state: ConversationState) -> ConversationState:
        history = [ChatMessage(role="system", content=system_prompt)]
        for m in state.get("messages", []):
            history.append(ChatMessage(role=m["role"].lower(), content=m["content"]))
        result = await provider.complete(
            ModelCall(model=state.get("model", "default"), messages=history, seed=state.get("seed"))
        )
        obj = parse_json_object(result.content)
        # 回合通过回复 {"tool": "...", "arguments": {...}} 来请求工具。
        if tool_executor is not None and isinstance(obj.get("tool"), str):
            args = obj.get("arguments", {})
            return {"pending_tool": {"tool": obj["tool"], "arguments": args}, "reply": ""}
        return {"pending_tool": None, "reply": result.content}

    async def invoke_tool(state: ConversationState) -> ConversationState:
        pending = state.get("pending_tool")
        assert pending is not None and tool_executor is not None
        tool = str(pending["tool"])
        args = pending["arguments"] if isinstance(pending["arguments"], dict) else {}
        output = await tool_executor(tool, args)
        messages = list(state.get("messages", []))
        messages.append({"role": "TOOL", "content": f"{tool} -> {output}"})
        return {
            "messages": messages,
            "tool_rounds": state.get("tool_rounds", 0) + 1,
            "pending_tool": None,
        }

    def route(state: ConversationState) -> str:
        if state.get("pending_tool") and state.get("tool_rounds", 0) < max_tool_rounds:
            return "invoke_tool"
        return END

    graph: StateGraph[ConversationState] = StateGraph(ConversationState)
    graph.add_node("chat_turn", chat_turn)
    graph.add_node("invoke_tool", invoke_tool)
    graph.add_edge(START, "chat_turn")
    graph.add_conditional_edges("chat_turn", route, {"invoke_tool": "invoke_tool", END: END})
    graph.add_edge("invoke_tool", "chat_turn")
    return graph.compile()
