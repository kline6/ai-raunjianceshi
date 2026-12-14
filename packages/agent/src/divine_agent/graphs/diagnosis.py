"""DIAGNOSIS 模式图（M3-4，docs/AI_AGENT.md §4.5 + §10）。

gather_context → classify_category（LLM）→ 结构化 :class:`Diagnosis` → END。

LLM 根因归类；调用方只对 LLM 已就绪的工作区调用它。
输出被校验进 Pydantic 模型；无法解析或超出枚举的
响应会安全降级为 ``MANUAL_TRIAGE``，置信度 0。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, TypedDict

from pydantic import BaseModel, Field, ValidationError

from divine_agent.graphs._util import complete_with_prompt, parse_json_object
from divine_agent.prompts.loader import load

if TYPE_CHECKING:
    from langgraph.graph.state import CompiledStateGraph

    from divine_agent.providers.base import LLMProvider

DiagnosisCategory = Literal["REGRESSION", "FLAKE", "INFRA", "SPEC_DRIFT", "MANUAL_TRIAGE"]


class Diagnosis(BaseModel):
    """结构化的诊断输出（docs/AI_AGENT.md §10）。"""

    category: DiagnosisCategory
    confidence: float = Field(ge=0.0, le=1.0)
    root_cause: str = Field(min_length=1, max_length=400)
    evidence_quote: str = Field(default="", max_length=500)
    change_quote: str | None = Field(default=None, max_length=500)
    suggested_fix: str | None = None
    rerun_recommended: bool = False


_FALLBACK = Diagnosis(
    category="MANUAL_TRIAGE",
    confidence=0.0,
    root_cause="Insufficient or unparseable evidence; manual triage required.",
)


class DiagnosisState(TypedDict, total=False):
    run_id: str
    evidence: str
    verified_changes: str
    model: str
    seed: int | None
    diagnosis: Diagnosis


def build_diagnosis_graph(
    provider: LLMProvider, *, prompt_version: str = "v2"
) -> CompiledStateGraph[DiagnosisState]:
    """编译绑定到 ``provider`` 的 DIAGNOSIS 图。"""
    from langgraph.graph import END, START, StateGraph

    system_prompt = load("diagnose-failure", prompt_version)

    async def gather_context(state: DiagnosisState) -> DiagnosisState:
        # 证据由调用方组装（日志 + 提交 + 历史）；这里我们
        # 只保证有一个非空字符串送到分类器。
        return {"evidence": state.get("evidence", "").strip()}

    async def classify_category(state: DiagnosisState) -> DiagnosisState:
        evidence = state.get("evidence", "")
        if not evidence:
            return {"diagnosis": _FALLBACK}
        # A failure log (or a bare commit ID) cannot demonstrate a code change.
        changes = state.get("verified_changes", "").strip()
        result = await complete_with_prompt(
            provider,
            model=state.get("model", "default"),
            system=system_prompt,
            user=f"Failure evidence:\n{evidence}\n\nVerified changes:\n{changes or '(none)'}",
            seed=state.get("seed"),
        )
        obj = parse_json_object(result.content)
        try:
            diagnosis = Diagnosis.model_validate(obj, strict=True)
        except ValidationError:
            return {"diagnosis": _FALLBACK}
        quote = diagnosis.evidence_quote.strip()
        change = (diagnosis.change_quote or "").strip()
        if (
            diagnosis.category == "MANUAL_TRIAGE"
            or not quote
            or quote not in evidence
            or not diagnosis.root_cause.strip()
            or (diagnosis.category == "REGRESSION" and not change)
            or (change and change not in changes)
        ):
            return {"diagnosis": _FALLBACK}
        return {"diagnosis": diagnosis}

    graph: StateGraph[DiagnosisState] = StateGraph(DiagnosisState)
    graph.add_node("gather_context", gather_context)
    graph.add_node("classify_category", classify_category)
    graph.add_edge(START, "gather_context")
    graph.add_edge("gather_context", "classify_category")
    graph.add_edge("classify_category", END)
    return graph.compile()
