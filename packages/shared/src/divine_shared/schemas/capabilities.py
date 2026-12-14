"""``GET /capabilities`` 的规范响应 schema。

这是公开 ``/capabilities`` 端点序列化的那 **一个** schema。它在
API 层由 ``divine_core`` 的就绪原语组装而成，并且当存在
工作区上下文时，再叠加工作区的 ``WorkspaceCapability``、
活跃的 ``LLMConfig`` 与 ``McpProvider`` 行。

轻量的 ``divine_core.capabilities.CapabilitySnapshot`` 保留给
内部服务层；这个更丰富的 schema 才是线上契约。``mcpProviders``
是 ``mcp_providers`` 的 JSON 别名。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from divine_shared.domain.enums import AutonomyLevel, LlmStatus


class McpProviderPublic(BaseModel):
    """公开的 MCP 服务商条目 —— 与 ``GET /mcp/providers`` 的行同形。"""

    id: str
    name: str
    kind: str
    health: str = "unknown"
    is_default: bool = Field(default=False, alias="isDefault")

    model_config = ConfigDict(populate_by_name=True)


class LLMSection(BaseModel):
    """工作区 LLM 服务商与就绪状态。"""

    status: LlmStatus = LlmStatus.NOT_CONFIGURED
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    is_test_provider: bool = False


class EmbeddingsSection(BaseModel):
    """Embeddings 后端信息（与 LLM 就绪状态无关）。"""

    enabled: bool
    backend: str
    model: str | None = None
    dim: int | None = None


class FeaturesSection(BaseModel):
    """由就绪状态与 embeddings 解析出的 13 个能力功能开关。"""

    manual_tcm: bool
    deterministic_runner: bool
    deterministic_generator_openapi: bool
    deterministic_generator_recorder: bool
    deterministic_generator_crawler: bool
    ai_generation: bool
    ai_execution_agentic: bool
    ai_diagnose: bool
    ai_conversation: bool
    semantic_search: bool
    fts_search: bool
    auto_defect_filing_ai: bool
    auto_defect_filing_rule: bool


class AutonomySection(BaseModel):
    """可用的自主度等级以及推荐的默认值。"""

    available: list[AutonomyLevel]
    default: AutonomyLevel


class AuthSection(BaseModel):
    """由进程设置解析出的认证相关能力开关（M1e）。

    仅当 Google OAuth 的 client id 与 client secret **两者** 都配置时，
    ``google_oauth_enabled`` 才为 ``True``；登录页完全依据该开关
    渲染 Google 按钮。
    """

    google_oauth_enabled: bool = False


class Capabilities(BaseModel):
    """完整的 ``GET /capabilities`` 响应。"""

    llm: LLMSection
    embeddings: EmbeddingsSection
    features: FeaturesSection
    autonomy: AutonomySection
    auth: AuthSection = Field(default_factory=AuthSection)
    version: str
    mcp_providers: list[McpProviderPublic] = Field(default_factory=list, alias="mcpProviders")
    build: str | None = None

    model_config = ConfigDict(populate_by_name=True)
