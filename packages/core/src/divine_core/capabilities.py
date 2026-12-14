"""工作区能力与 LLM 就绪状态的基元。"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class LlmStatus(StrEnum):
    """工作区生效 LLM 配置的就绪状态。"""

    NOT_CONFIGURED = "not_configured"
    VALIDATION_REQUIRED = "validation_required"
    READY = "ready"


class AutonomyLevel(StrEnum):
    """工作区自主度旋钮。没有就绪 LLM 的工作区为 manual。"""

    MANUAL = "manual"
    ASSIST = "assist"
    SEMI_AUTO = "semi_auto"
    AUTO = "auto"


class LLMInfo(BaseModel):
    """通过 /capabilities 暴露的 LLM 服务商信息。"""

    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    is_test_provider: bool = False
    status: LlmStatus = LlmStatus.NOT_CONFIGURED


class McpProviderInfo(BaseModel):
    """能力快照中的 MCP 服务商条目。"""

    id: str
    name: str
    kind: str
    health: str = "unknown"
    is_default: bool = False


class EmbeddingsInfo(BaseModel):
    """通过 /capabilities 暴露的 embeddings 后端信息。"""

    enabled: bool = False
    backend: str = "none"
    model: str | None = None
    dim: int | None = None


class AutonomyInfo(BaseModel):
    """当前 LLM 就绪状态下的自主度可用性与默认值。"""

    available: list[AutonomyLevel]
    default: AutonomyLevel


class CapabilitySnapshot(BaseModel):
    """解析后能力的不可变视图。"""

    llm: LLMInfo = Field(default_factory=LLMInfo)
    embeddings: EmbeddingsInfo = Field(default_factory=EmbeddingsInfo)
    features: dict[str, bool]
    autonomy: AutonomyInfo
    mcp_providers: list[McpProviderInfo] = Field(default_factory=list)
    version: str = "0.1.0"


class EmbeddingsConfig(BaseModel):
    """解析后的 embeddings 后端配置（与 LLM 层级无关）。

    ``dim`` 是 Alembic 迁移时固定的向量维度，用于
    确定 ``document_chunk.embedding`` 的大小。见 docs/CAPABILITY_TIERS.md §5。
    """

    enabled: bool = False
    backend: str = "none"
    model: str | None = None
    dim: int | None = None


def resolve_embeddings() -> EmbeddingsConfig:
    """在环境基线处 embeddings 处于关闭状态（``EmbeddingsConfig(enabled=False)``）。

    不走环境配置：语义搜索功能开关跟随这个基线，而
    embedder 运行时（``divine_core.embeddings.get_embedder``）独立解析。
    保留为函数，是为了日后加入工作区驱动的 embeddings 配置时，
    快照/功能构建方有一个稳定的接缝。
    """
    return EmbeddingsConfig(enabled=False)


def compute_features(llm_ready: bool, embeddings: EmbeddingsConfig) -> dict[str, bool]:
    """由工作区 LLM 就绪状态与 embeddings 构建功能开关。"""
    return {
        "manual_tcm": True,
        "deterministic_runner": llm_ready,
        "deterministic_generator_openapi": True,
        "deterministic_generator_recorder": llm_ready,
        "deterministic_generator_crawler": llm_ready,
        "ai_generation": llm_ready,
        "ai_execution_agentic": llm_ready,
        "ai_diagnose": llm_ready,
        "ai_conversation": llm_ready,
        "semantic_search": embeddings.enabled,
        "fts_search": True,
        "auto_defect_filing_ai": llm_ready,
        "auto_defect_filing_rule": True,
    }


def compute_autonomy(llm_ready: bool) -> AutonomyInfo:
    """返回当前 LLM 就绪状态对应的自主度选项。"""
    if not llm_ready:
        return AutonomyInfo(available=[AutonomyLevel.MANUAL], default=AutonomyLevel.MANUAL)
    return AutonomyInfo(
        available=[
            AutonomyLevel.MANUAL,
            AutonomyLevel.ASSIST,
            AutonomyLevel.SEMI_AUTO,
            AutonomyLevel.AUTO,
        ],
        default=AutonomyLevel.ASSIST,
    )


def resolve_capabilities() -> CapabilitySnapshot:
    """返回未配置工作区 LLM 时的部署基线。"""
    embeddings_cfg = resolve_embeddings()
    return CapabilitySnapshot(
        llm=LLMInfo(),
        embeddings=EmbeddingsInfo(
            enabled=embeddings_cfg.enabled,
            backend=embeddings_cfg.backend,
            model=embeddings_cfg.model,
            dim=embeddings_cfg.dim,
        ),
        features=compute_features(False, embeddings_cfg),
        autonomy=compute_autonomy(False),
        mcp_providers=[],
    )
