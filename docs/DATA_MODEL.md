# docs/DATA_MODEL.md

> Divine OSS 的 SQLAlchemy 2.0（异步）schema 与 Pydantic v2 领域模型。**事实来源**——新增或修改模型时，请在同一 PR 内更新本文档。

> **当前 schema：**迁移 `0051_remove_capability_tiers` 移除了
> `workspace_capabilities.tier`、`runs.tier_at_runtime` 和
> `workspaces.strict_zero_validation`。下文较早的表属于迁移历史。

> ℹ️ **当前已构建：**schema 已推进到 Alembic 迁移 `0051`。请对照 `packages/db/alembic/versions/` 核实。
>
> 技术栈：Python 3.12 · FastAPI · Pydantic v2 · SQLAlchemy 2.0（异步）· Alembic · Postgres 16 + `pgvector`。**仅支持 Postgres。**OSS v1.0 不支持 SQLite/MySQL/Mongo。
>
> 交叉链接：[API.md](./API.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md) · [MCP_PLUGINS.md](./MCP_PLUGINS.md) · [AUTONOMY.md](./AUTONOMY.md) · [GENERATORS.md](./GENERATORS.md)。

---

## 1. ER 图

```
Workspace ──< User (经由 Membership)
   │
   ├──< Project ──< Suite ──< TestCase ──< TestStep (mcp_provider, target_kind)
   │                              │           └──< Artifact (经由 RunStep)
   │                              │
   │                              ├──< CaseTag
   │                              ├──< RequirementLink ──> Requirement
   │                              └──< CodeExport (Playwright/Cypress/Selenium)
   │
   ├──< Run (tier_at_runtime) ──< RunStep ──< Artifact
   │
   ├──< Defect (agent_diagnosis_kind) ──> TestCase
   │       └──> ExternalIssue (Jira/Linear/GitHub)
   │
   ├──< Integration  ◄── (kind 已扩展：MCP_API, MCP_POSTGRES, MCP_K8S, …)
   │
   ├──< McpProvider (注册表，按工作区，默认路由)
   │
   ├──< LLMConfig (工作区范围，AES-GCM 密钥)
   │
   ├──< Invitation (仅邀请注册，token 哈希)
   │
   ├──< WorkspaceCapability (物化的 tier + 自主度快照)
   │
   ├──< AgentSession (prompt_version, seed, temperature, cost_usd, provider)
   │       └──< AgentMessage ──< AgentToolCall (mcp_provider)
   │
   ├──< PromptVersion (被 AgentSession 引用)
   │
   ├──< GeneratorRun (确定性生成器：openapi/recorder/heuristic/…)
   │
   ├──< EvalRun (v1.x 评测框架——schema 在 v1.0 已存在)
   │
   ├──< Document (PRD、OpenAPI、URL 抓取、…)
   │       └──< DocumentChunk (内容分块；embedding 列已在 0045 中移除)
   │
   └──< AuditLog

User ──< PasswordResetRequest (接入 SMTP 前的人工重置链接审核)
```

---

## 2. Pydantic v2 领域模型

> 领域模型位于 `packages/shared/domain/`，由服务层与 API 序列化使用。它是 **DB 无关的**：不导入 SQLAlchemy。ORM ↔ 领域的映射由服务 / 仓库完成。
>
> 约定：
> - `BaseModel` 使用 `model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True, populate_by_name=True)`，因此实例可直接由 ORM 行构建。
> - 字段 ID 标注为 `Annotated[str, Field(min_length=1)]`。
> - 日期时间始终为 UTC（`datetime`）。
> - 枚举位于 `packages/shared/domain/enums.py`（见 §6）。

```python
# packages/shared/domain/base.py
from __future__ import annotations
from datetime import datetime
from typing import Annotated, Any
from pydantic import BaseModel, ConfigDict, Field


class DomainModel(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        str_strip_whitespace=True,
        populate_by_name=True,
        use_enum_values=False,
    )
```

### 2.1 租户与身份

```python
# packages/shared/domain/workspace.py
import uuid
from .base import DomainModel
from .enums import Role, Tier, AutonomyLevel


class Workspace(DomainModel):
    id: str
    slug: str
    name: str
    region: str = "ap-southeast-1"
    created_at: datetime
    updated_at: datetime


class User(DomainModel):
    id: str
    email: str
    name: str
    avatar_url: str | None = None
    must_change_password: bool = False
    created_at: datetime


class Membership(DomainModel):
    id: str
    workspace_id: str
    user_id: uuid.UUID
    role: Role = Role.QA
    created_at: datetime


class Invitation(DomainModel):
    id: str
    workspace_id: str
    email: str
    role: Role
    expires_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None
    created_by: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class PasswordResetRequest(DomainModel):
    id: str
    email: str
    expires_at: datetime
    used_at: datetime | None = None
    created_at: datetime
```

### 2.2 项目、测试集、测试用例、步骤（含计算得到的 `executable`）

```python
# packages/shared/domain/case.py
import uuid
from .base import DomainModel
from .enums import (
    CaseSource, CaseStatus, Priority, TargetKind, Tier,
)


class TestStep(DomainModel):
    id: str
    case_id: str
    order: int
    action: str
    expected: str
    code: str | None = None
    data: dict[str, Any] | None = None
    mcp_provider: str = "playwright-mcp"       # NEW
    target_kind: TargetKind = TargetKind.FE_WEB # NEW

    def executable(self, tier: Tier) -> bool:
        """
        Computed: a step is executable iff:
          - it has explicit `code` (deterministic), OR
          - the workspace has LLM tier (LOCAL/CLOUD) and an `action` (agentic translate).
        """
        if self.code:
            return True
        return tier in (Tier.LOCAL, Tier.CLOUD) and bool(self.action)


class TestCase(DomainModel):
    id: str
    suite_id: str
    public_id: str
    name: str
    description: str | None = None
    preconditions: str | None = None
    source: CaseSource
    status: CaseStatus = CaseStatus.ACTIVE
    priority: Priority = Priority.P2
    owner_id: uuid.UUID | None = None
    generated_by: str | None = None
    generated_from: dict[str, Any] | None = None
    estimated_ms: int | None = None
    # Phase 2 (lifecycle ingest): automation linkage + denormalized last-run.
    automation_file_path: str | None = None
    automation_code: str | None = None  # full generated source — powers the web Code tab
    last_run_id: str | None = None
    last_run_result: str | None = None  # PASSED | FAILED | SKIPPED | ERROR
    last_run_at: datetime | None = None
    last_failure_reason: str | None = None
    last_duration_ms: int | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    steps: list[TestStep] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
```

### 2.3 能力与自主度快照

```python
# packages/shared/domain/capability.py
from .base import DomainModel
from .enums import Tier, AutonomyLevel


class CapabilityFeatures(DomainModel):
    tcm: bool = True
    deterministic_run: bool = True
    mcp_plugins: bool = True
    ai_generation: bool = False
    ai_diagnosis: bool = False
    code_export: bool = True
    rag: bool = False
    embeddings: str = "none"  # "none" | "fastembed" | "openai" | "cohere"


class WorkspaceCapability(DomainModel):
    workspace_id: str
    tier: Tier
    autonomy_level: AutonomyLevel
    features: CapabilityFeatures
    updated_at: datetime
```

### 2.4 LLM 配置（只写密钥）

```python
# packages/shared/domain/llm_config.py
from .base import DomainModel


class LLMConfigPublic(DomainModel):
    """Returned by API — `api_key` is never serialised."""
    id: str
    workspace_id: str
    provider: str       # "anthropic" | "openai" | "ollama" | …
    model: str
    config: dict[str, Any] = Field(default_factory=dict)
    is_active: bool
    created_at: datetime
    updated_at: datetime
    last_validated_at: datetime | None = None


class LLMConfigWrite(DomainModel):
    provider: str
    model: str
    api_key: str = Field(..., min_length=1, repr=False)
    config: dict[str, Any] = Field(default_factory=dict)
```

### 2.5 MCP 服务商注册表

```python
# packages/shared/domain/mcp.py
from .base import DomainModel
from .enums import McpTransport


class McpProviderPublic(DomainModel):
    id: str
    workspace_id: str
    name: str
    kind: str  # "browser-use" | "playwright" | "api" | "postgres" | "kubernetes" | "custom"
    endpoint: str
    transport: McpTransport
    config: dict[str, Any] = Field(default_factory=dict)
    is_default_for_target: dict[str, bool] = Field(default_factory=dict)
    health_status: str = "unknown"
    created_at: datetime


class McpProviderWrite(DomainModel):
    name: str
    kind: str
    endpoint: str
    transport: McpTransport
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict, repr=False)
    is_default_for_target: dict[str, bool] = Field(default_factory=dict)
```

### 2.6 执行、执行步骤、产物

```python
class Run(DomainModel):
    id: str
    public_id: str
    project_id: str
    name: str
    branch: str | None = None
    commit_sha: str | None = None
    env: str = "staging"
    trigger: RunTrigger
    triggered_by: str | None = None
    status: RunStatus = RunStatus.QUEUED
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = None
    tier_at_runtime: Tier  # NEW
    total_steps: int = 0
    passed_steps: int = 0
    failed_steps: int = 0
    metadata_json: dict[str, Any] | None = Field(default=None, alias="metadata")
    created_at: datetime
```

### 2.7 缺陷

```python
import uuid


class Defect(DomainModel):
    id: str
    public_id: str
    workspace_id: str
    test_case_id: str | None = None
    run_id: str | None = None
    requirement_id: str | None = None
    title: str
    description: str | None = None
    severity: Severity
    status: DefectStatus = DefectStatus.OPEN
    component: str | None = None
    assignee_id: uuid.UUID | None = None
    agent_diagnosis: str | None = None
    agent_diagnosis_kind: DiagnosisKind = DiagnosisKind.MANUAL_TRIAGE  # NEW
    agent_confidence: float | None = None
    stack_trace: str | None = None
    created_by: str
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None
```

### 2.8 智能体会话、消息、工具调用（可复现性）

```python
import uuid


class AgentSession(DomainModel):
    id: str
    workspace_id: str
    user_id: uuid.UUID | None
    kind: AgentSessionKind
    status: str = "active"
    model_id: str
    provider: str                          # NEW: "anthropic" | "openai" | …
    prompt_version_id: str | None = None   # NEW
    seed: int | None = None                # NEW
    temperature: float | None = None       # NEW
    cost_usd: Decimal | None = None        # NEW
    tokens_in: int = 0
    tokens_out: int = 0
    metadata_json: dict[str, Any] | None = Field(default=None, alias="metadata")
    started_at: datetime
    completed_at: datetime | None = None


class AgentToolCall(DomainModel):
    id: str
    message_id: str
    tool_name: str
    mcp_provider: str | None = None        # NEW (None if not MCP-routed)
    input: dict[str, Any]
    output: dict[str, Any] | None = None
    status: str = "running"
    duration_ms: int | None = None
    error_msg: str | None = None
    created_at: datetime
```

---

## 3. SQLAlchemy 2.0 异步 ORM 模型

> ORM 位于 `packages/db/models/`。单一 `Base`，所有模型均适配异步。默认**禁用**懒加载（`lazy="raise"`）；`selectinload`/`joinedload` 由服务层显式使用。驱动：通过 `postgresql+asyncpg://…` 使用 `asyncpg`。

### 3.1 基类与工具

```python
# packages/db/models/base.py
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import MetaData, DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from cuid2 import Cuid

_cuid = Cuid(length=24)
def cuid() -> str: return _cuid.generate()
# Exception: FK to `users.id` is UUID (FastAPI-Users base).


NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
```

> **命名约定——保留属性 `metadata`。**数据库中任何名为 `metadata` 的列都映射到 Python 属性 `metadata_json`，因为 `metadata` 在 SQLAlchemy `DeclarativeBase` 上是保留属性（它会遮蔽 `Base.metadata`）。写法：`metadata_json: Mapped[dict | None] = mapped_column(JSONB, name="metadata")`。对应的 Pydantic 领域模型使用 `metadata_json: ... = Field(alias="metadata")`，使序列化后的 JSON 仍为 `"metadata": {...}`——[API.md](./API.md) 中的 API 约定保持不变。受影响的表：`runs`、`artifacts`、`agent_sessions`、`agent_messages`、`document_chunks`、`audit_logs`。

### 3.2 租户

```python
# packages/db/models/tenancy.py
from __future__ import annotations
import uuid
from sqlalchemy import String, ForeignKey, UniqueConstraint, Index, Enum as SAEnum, DateTime, Boolean, func, text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from fastapi_users_db_sqlalchemy import SQLAlchemyBaseUserTableUUID
from .base import Base, TimestampMixin, cuid
from packages.shared.domain.enums import Role


class Workspace(Base, TimestampMixin):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    region: Mapped[str] = mapped_column(String(32), default="ap-southeast-1")

    # NEW (M1d) — controls `STEPS_REQUIRE_CODE_IN_ZERO_LLM` enforcement
    # (see CAPABILITY_TIERS §6.3). When true (default), the ZERO-tier validator
    # rejects test steps without executable code; flipping to false lets a
    # workspace stage manual-only cases before the runner is configured.
    strict_zero_validation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
    )
    # NEW (M1d) — workspace-scoped MCP routing override map, per MCP_PLUGINS §4.1.
    # Shape: {"<target_kind>": "<mcp_provider_name>"}; merged below the
    # suite-level override (Suite.mcp_routing_overrides) at resolve time.
    mcp_routing_overrides: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="'{}'",
    )

    memberships: Mapped[list["Membership"]] = relationship(back_populates="workspace", cascade="all, delete-orphan")
    projects: Mapped[list["Project"]] = relationship(back_populates="workspace", cascade="all, delete-orphan")


class User(SQLAlchemyBaseUserTableUUID, Base):
    """
    Canonical users table for Divine. Extends FastAPI-Users'
    `fastapi_users_db_sqlalchemy.SQLAlchemyBaseUserTableUUID` — that base
    contributes `id (UUID, PK)`, `email`, `hashed_password`, `is_active`,
    `is_superuser`, `is_verified`. Divine adds the columns below.

    Migration responsibility:
      - **M0 task 7** (FastAPI-Users setup) creates the base `users` + `oauth_account`
        tables via the FastAPI-Users initial migration (Alembic rev N).
      - **M1a `users` extension** is a separate Alembic migration (rev N+M) that
        adds `name`, `avatar_url`, `created_at`/`updated_at` — additive only,
        keeps the FastAPI-Users base untouched.
    """
    __tablename__ = "users"

    # Divine-specific additions on top of the FastAPI-Users base.
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )

    # NOTE: `id` is **UUID** (from the FastAPI-Users base) — different from the
    # cuid2 strings used elsewhere. All FK columns that point at `users.id`
    # must therefore be declared as UUID, not String(30). See e.g.
    # `memberships.user_id`, `audit_logs.user_id`, `agent_sessions.user_id`.


class Membership(Base, TimestampMixin):
    __tablename__ = "memberships"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[Role] = mapped_column(SAEnum(Role, name="role"), default=Role.QA, nullable=False)

    workspace: Mapped[Workspace] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship()

    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_memberships_workspace_user"),
        Index("ix_memberships_user_id", "user_id"),
    )
```

### 3.3 项目、测试集

```python
# packages/db/models/project.py
class Project(Base, TimestampMixin):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2048))

    # NEW (M1d) — optional pinned smoke suite used as the gating target for
    # webhook-triggered runs (M1d-16) and for the autopilot "promote to gating"
    # action (M1d-26). NULL means project has no gating suite configured;
    # webhook handler should reject the request with 422 in that case.
    gating_suite_id: Mapped[str | None] = mapped_column(
        String(30), ForeignKey("suites.id"), nullable=True,
    )

    workspace: Mapped[Workspace] = relationship(back_populates="projects")
    suites: Mapped[list["Suite"]] = relationship(back_populates="project", cascade="all, delete-orphan")

    __table_args__ = (UniqueConstraint("workspace_id", "slug", name="uq_projects_workspace_slug"),)


class Suite(Base, TimestampMixin):
    __tablename__ = "suites"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(2048))
    order: Mapped[int] = mapped_column(default=0)

    # NEW (M1d) — suite-scoped MCP routing override, per MCP_PLUGINS §4.1.
    # Precedence: suite > workspace > registry default. Shape mirrors
    # Workspace.mcp_routing_overrides: {"<target_kind>": "<mcp_provider_name>"}.
    mcp_routing_overrides: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="'{}'",
    )

    # NEW (M1d) — soft-delete tombstone. Set by `DELETE /suites/:id`
    # (cascade soft-delete via `confirmCascade=true`) and cleared by
    # `POST /suites/:id/restore`. List endpoints filter `deleted_at IS NULL`
    # by default; admin queries opt-in via `includeDeleted=true`. 30-day
    # retention then hard-purge sweeper (deferred to M2+).
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )

    project: Mapped[Project] = relationship(back_populates="suites")

    __table_args__ = (
        Index("ix_suites_project_id", "project_id"),
        # Partial index — fast lookup of active (non-deleted) suites scoped
        # by workspace via JOIN to projects. Covers the default list query.
        Index(
            "ix_suites_project_active",
            "project_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )
```

### 3.4 测试用例、步骤（含 `mcp_provider`、`target_kind`）

```python
# packages/db/models/case.py
import uuid
from sqlalchemy import Text, Integer, ForeignKey, UniqueConstraint, Index, Enum as SAEnum, JSON
from sqlalchemy.dialects.postgresql import JSONB, UUID
from packages.shared.domain.enums import (
    CaseSource, CaseStatus, Priority, TargetKind,
)


class TestCase(Base, TimestampMixin):
    __tablename__ = "test_cases"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    suite_id: Mapped[str] = mapped_column(ForeignKey("suites.id", ondelete="CASCADE"), nullable=False)
    public_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    # `name` = legacy/compat field (historically mixed human titles and generated
    # slugs; also the publish idempotency fallback key). NOT a display field.
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Migration 0044 — title/slug split:
    # `title` = human-readable display title (REQUIRED; the ONLY field the UI
    #   renders as a case heading). Backfilled from `name` (slug-shaped names are
    #   humanized to sentence case); write paths derive it server-side via
    #   `divine_shared.text.derive_title` when a publisher omits it.
    # `slug`  = technical key (generated test function name, automation key,
    #   run-ingest match key). NULL for manually-authored cases.
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str | None] = mapped_column(String(255))  # + ix_test_cases_suite_slug
    description: Mapped[str | None] = mapped_column(Text)
    preconditions: Mapped[str | None] = mapped_column(Text)
    source: Mapped[CaseSource] = mapped_column(SAEnum(CaseSource, name="case_source"), nullable=False)
    status: Mapped[CaseStatus] = mapped_column(SAEnum(CaseStatus, name="case_status"), default=CaseStatus.ACTIVE)
    priority: Mapped[Priority] = mapped_column(SAEnum(Priority, name="priority"), default=Priority.P2)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    generated_by: Mapped[str | None] = mapped_column(String(64))
    generated_from: Mapped[dict | None] = mapped_column(JSONB)
    estimated_ms: Mapped[int | None] = mapped_column(Integer)
    # Phase 2 (lifecycle ingest) — migration 0040_tcm_automation_lastrun
    automation_file_path: Mapped[str | None] = mapped_column(String(512))
    automation_code: Mapped[str | None] = mapped_column(Text)
    # Phase 2b (deterministic translate + review gate) — migration 0041_tcm_automation_review.
    # automation_status: NULL = none | "draft" (awaiting review) | "approved" (runner may pin & run).
    # State machine + runner guard = divine_shared.domain.automation_review.
    automation_status: Mapped[str | None] = mapped_column(String(16))
    automation_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    automation_reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    last_run_id: Mapped[str | None] = mapped_column(String(32))
    last_run_result: Mapped[str | None] = mapped_column(String(16))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure_reason: Mapped[str | None] = mapped_column(Text)
    last_duration_ms: Mapped[int | None] = mapped_column(Integer)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # NEW (M1d) — manual sort key within a suite. Drives the UI drag-reorder
    # endpoint (M1d-12) and the suite execution order in deterministic runs.
    # Default 0; ties broken by `created_at` ASC at the service layer.
    order_in_suite: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", index=True,
    )

    suite: Mapped[Suite] = relationship()
    steps: Mapped[list["TestStep"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="TestStep.order",
    )
    tags: Mapped[list["CaseTag"]] = relationship(cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_test_cases_suite_status", "suite_id", "status"),
        Index("ix_test_cases_source", "source"),
        Index("ix_test_cases_deleted_at", "deleted_at"),
        Index("ix_test_cases_suite_order", "suite_id", "order_in_suite"),
    )


class TestStep(Base):
    __tablename__ = "test_steps"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False)
    order: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    expected: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSONB)

    # NEW — per-step MCP routing
    mcp_provider: Mapped[str] = mapped_column(String(64), default="playwright-mcp", nullable=False)
    target_kind: Mapped[TargetKind] = mapped_column(
        SAEnum(TargetKind, name="target_kind"),
        default=TargetKind.FE_WEB,
        nullable=False,
    )

    case: Mapped[TestCase] = relationship(back_populates="steps")

    __table_args__ = (
        UniqueConstraint("case_id", "order", name="uq_test_steps_case_order"),
        Index("ix_test_steps_mcp_provider", "mcp_provider"),
        Index("ix_test_steps_target_kind", "target_kind"),
    )

    # NOTE: `executable` is intentionally NOT a column — it depends on workspace tier
    # at read time. See domain model `TestStep.executable(tier)`.


class CaseTag(Base):
    __tablename__ = "case_tags"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False)
    tag: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("case_id", "tag", name="uq_case_tags_case_tag"),
        Index("ix_case_tags_tag", "tag"),
    )
```

### 3.5 需求与可追溯性

```python
class Requirement(Base, TimestampMixin):
    __tablename__ = "requirements"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    public_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(255))
    external_url: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (Index("ix_requirements_project_id", "project_id"),)


class RequirementLink(Base):
    __tablename__ = "requirement_links"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    requirement_id: Mapped[str] = mapped_column(ForeignKey("requirements.id", ondelete="CASCADE"), nullable=False)
    case_id: Mapped[str] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (UniqueConstraint("requirement_id", "case_id", name="uq_requirement_links_req_case"),)
```

### 3.6 执行、RunStep、产物

```python
# packages/db/models/run.py
from packages.shared.domain.enums import (
    RunStatus, RunTrigger, StepOutcome, ArtifactKind, Tier,
)


class Run(Base, TimestampMixin):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    public_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    branch: Mapped[str | None] = mapped_column(String(120))
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    env: Mapped[str] = mapped_column(String(32), default="staging")
    trigger: Mapped[RunTrigger] = mapped_column(SAEnum(RunTrigger, name="run_trigger"), nullable=False)
    triggered_by: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[RunStatus] = mapped_column(SAEnum(RunStatus, name="run_status"), default=RunStatus.QUEUED)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)

    # NEW — captured at run start so historical runs remain reproducible
    tier_at_runtime: Mapped[Tier] = mapped_column(SAEnum(Tier, name="tier"), nullable=False)

    total_steps: Mapped[int] = mapped_column(Integer, default=0)
    passed_steps: Mapped[int] = mapped_column(Integer, default=0)
    failed_steps: Mapped[int] = mapped_column(Integer, default=0)
    # `metadata` is reserved on DeclarativeBase → Python attr renamed to `metadata_json`;
    # DB column name stays `metadata`. See §3.1 naming-convention note.
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, name="metadata")

    __table_args__ = (
        Index("ix_runs_project_status", "project_id", "status"),
        Index("ix_runs_created_at", "created_at"),
        Index("ix_runs_tier", "tier_at_runtime"),
    )

    # --- Run dedup (M1d) ---------------------------------------------------
    # Webhook-triggered and ad-hoc "run now" requests are de-duplicated at the
    # **application layer** via Redis SETNX with key
    #   `dedup:run:{project_id}:{commit_sha}:{trigger}`
    # and a 60-second TTL. The first request that wins the SETNX proceeds to
    # create the Run row; subsequent requests within the TTL window return
    # 409 with the existing run id.
    #
    # **No Postgres partial unique index for this case** — Postgres rejects
    # non-IMMUTABLE expressions (`NOW()`, `CURRENT_TIMESTAMP`, ...) inside
    # partial-index WHERE clauses, so a TTL-style index like
    #   `UNIQUE (project_id, commit_sha, trigger) WHERE created_at > NOW() - '60s'`
    # cannot be created. Redis is the source of truth for the dedup window.


class RunStep(Base, TimestampMixin):
    __tablename__ = "run_steps"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    case_id: Mapped[str] = mapped_column(ForeignKey("test_cases.id"), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[StepOutcome] = mapped_column(SAEnum(StepOutcome, name="step_outcome"), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    stdout: Mapped[str | None] = mapped_column(Text)
    stderr: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    error_stack: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("ix_run_steps_run_outcome", "run_id", "outcome"),)


class Artifact(Base, TimestampMixin):
    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    run_step_id: Mapped[str] = mapped_column(ForeignKey("run_steps.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[ArtifactKind] = mapped_column(SAEnum(ArtifactKind, name="artifact_kind"), nullable=False)
    url: Mapped[str] = mapped_column(String(1024), nullable=False)  # s3:// or file://
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    # `metadata` reserved on DeclarativeBase → Python attr `metadata_json`, DB column `metadata`.
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, name="metadata")

    __table_args__ = (Index("ix_artifacts_run_step_id", "run_step_id"),)
```

### 3.7 缺陷与外部议题

```python
# packages/db/models/defect.py
import uuid
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import UUID
from packages.shared.domain.enums import Severity, DefectStatus, DiagnosisKind


class Defect(Base, TimestampMixin):
    __tablename__ = "defects"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    public_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    test_case_id: Mapped[str | None] = mapped_column(ForeignKey("test_cases.id"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"))
    requirement_id: Mapped[str | None] = mapped_column(ForeignKey("requirements.id"))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    severity: Mapped[Severity] = mapped_column(SAEnum(Severity, name="severity"), nullable=False)
    status: Mapped[DefectStatus] = mapped_column(SAEnum(DefectStatus, name="defect_status"), default=DefectStatus.OPEN)
    component: Mapped[str | None] = mapped_column(String(120))
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    agent_diagnosis: Mapped[str | None] = mapped_column(Text)

    # NEW — diagnosis kind drives downstream automation (retry / block / triage-manual)
    agent_diagnosis_kind: Mapped[DiagnosisKind] = mapped_column(
        SAEnum(DiagnosisKind, name="diagnosis_kind"),
        default=DiagnosisKind.MANUAL_TRIAGE,
        nullable=False,
    )
    agent_confidence: Mapped[float | None] = mapped_column()
    stack_trace: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_defects_workspace_status", "workspace_id", "status"),
        Index("ix_defects_severity", "severity"),
        Index("ix_defects_diagnosis_kind", "agent_diagnosis_kind"),
        # NEW (M1d) — prevents DefectAutoFiler from double-filing the same
        # (run, case) pair on runner retry. Manual defects on the same pair
        # are still allowed because the predicate excludes them.
        Index(
            "uq_defects_auto_dedup",
            "run_id",
            "test_case_id",
            unique=True,
            postgresql_where=text("created_by = 'system'"),
        ),
    )


class ExternalIssue(Base, TimestampMixin):
    __tablename__ = "external_issues"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    defect_id: Mapped[str] = mapped_column(ForeignKey("defects.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    external_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("provider", "external_id", name="uq_external_issues_provider_external"),)
```

### 3.8 集成（kind 枚举已扩展）

```python
# packages/db/models/integration.py
from sqlalchemy import LargeBinary
from packages.shared.domain.enums import IntegrationKind


class Integration(Base, TimestampMixin):
    __tablename__ = "integrations"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[IntegrationKind] = mapped_column(SAEnum(IntegrationKind, name="integration_kind"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    config: Mapped[dict] = mapped_column(JSONB, nullable=False)

    # secrets stored as AES-GCM blob — see §12
    secrets_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)

    status: Mapped[str] = mapped_column(String(32), default="active")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_integrations_workspace_kind", "workspace_id", "kind"),)
```

### 3.9 智能体（会话 / 消息 / 工具调用）——可复现性字段

```python
# packages/db/models/agent.py
import uuid
from sqlalchemy import Numeric, Float
from sqlalchemy.dialects.postgresql import UUID
from packages.shared.domain.enums import AgentSessionKind, MessageRole


class AgentSession(Base, TimestampMixin):
    __tablename__ = "agent_sessions"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    kind: Mapped[AgentSessionKind] = mapped_column(SAEnum(AgentSessionKind, name="agent_session_kind"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active")
    model_id: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)            # NEW
    prompt_version_id: Mapped[str | None] = mapped_column(                       # NEW
        ForeignKey("prompt_versions.id"),
    )
    seed: Mapped[int | None] = mapped_column(Integer)                            # NEW
    temperature: Mapped[float | None] = mapped_column(Float)                     # NEW
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))             # NEW
    # `metadata` reserved on DeclarativeBase → Python attr `metadata_json`, DB column `metadata`.
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, name="metadata")
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_agent_sessions_workspace_kind", "workspace_id", "kind"),
        Index("ix_agent_sessions_provider", "provider"),
    )


class AgentMessage(Base, TimestampMixin):
    __tablename__ = "agent_messages"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    session_id: Mapped[str] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[MessageRole] = mapped_column(SAEnum(MessageRole, name="message_role"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # `metadata` reserved on DeclarativeBase → Python attr `metadata_json`, DB column `metadata`.
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, name="metadata")

    __table_args__ = (Index("ix_agent_messages_session_id", "session_id"),)


class AgentToolCall(Base, TimestampMixin):
    __tablename__ = "agent_tool_calls"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    message_id: Mapped[str] = mapped_column(ForeignKey("agent_messages.id", ondelete="CASCADE"), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(120), nullable=False)
    mcp_provider: Mapped[str | None] = mapped_column(String(64))   # NEW
    input: Mapped[dict] = mapped_column(JSONB, nullable=False)
    output: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(32), default="running")
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_msg: Mapped[str | None] = mapped_column(Text)
```

### 3.10 文档与 DocumentChunk

> `embedding` 这个 pgvector 列**已在迁移 0045 中移除**（2026-07-04）——原计划的 RAG-to-LLM 流水线从未构建，已被智能体优先的流程取代（IDE 编码智能体通过 MCP 直接读取仓库/PRD 上下文）。

```python
# packages/db/models/document.py
from packages.shared.domain.enums import DocumentKind


class Document(Base, TimestampMixin):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[DocumentKind] = mapped_column(SAEnum(DocumentKind, name="document_kind"), nullable=False)
    source: Mapped[str] = mapped_column(String(1024), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meta: Mapped[dict | None] = mapped_column(JSONB)

    __table_args__ = (Index("ix_documents_workspace_kind", "workspace_id", "kind"),)


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    # `metadata` reserved on DeclarativeBase → Python attr `metadata_json`, DB column `metadata`.
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, name="metadata")

    __table_args__ = (
        Index("ix_document_chunks_document_id", "document_id"),
    )
```

### 3.11 审计日志

```python
import uuid
from sqlalchemy.dialects.postgresql import UUID


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str | None] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # `metadata` reserved on DeclarativeBase → Python attr `metadata_json`, DB column `metadata`.
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, name="metadata")
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_audit_logs_workspace_created", "workspace_id", "created_at"),)
```

账户级事件（例如修改个人显示名称）不归属工作区，使用 `workspace_id=NULL`；
工作区审计列表和导出仅包含该工作区的记录。

> **自主度扩展字段存放在 `metadata_json` 中。**JSONB `metadata`
> 列是 AUTONOMY.md §12 所述自主度叠加字段的规范落点——`actor_type`、`actor_id`、`target_type`、`target_id`、
> `autonomy_level_at_time`、`overrides_at_time`、`before`、`after`、`correlation_id` 和 `reason`。不需要改动 schema：
> 写入方**必须**把这些键填进 `metadata_json`，而不是新增顶层
> 列。AUTONOMY.md §12 将改为引用此 schema，
> 不再重复描述。

---

## 4. OSS 转型新增的表

### 4.1 `llm_configs` —— 工作区 LLM 服务商

```python
# packages/db/models/llm_config.py
from sqlalchemy import LargeBinary, Boolean


class LLMConfig(Base, TimestampMixin):
    __tablename__ = "llm_configs"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)

    # AES-GCM (see §12). Always nullable so ZERO tier can have a row with no key.
    api_key_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)

    config_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # NEW (0049) — how the provider authenticates: "api_key" or "oauth".
    auth_method: Mapped[str] = mapped_column(String(16), nullable=False, default="api_key")
    # NEW (0049) — AES-GCM (see §12) JSON blob for Sign in with ChatGPT:
    # {access_token, refresh_token, id_token, expires_at, account_id, email}.
    # One blob rather than a column per token: a refresh rewrites the whole set,
    # and nothing queries by token or expiry.
    oauth_tokens_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)

    __table_args__ = (
        Index("ix_llm_configs_workspace_active", "workspace_id", "is_active"),
    )
```

同一时刻只填充一种凭据：设置其中一个会清除另一个，因此切换
`auth_method` 不会把旧凭据留在该行上。
`provider = "chatgpt"` 仅在 `auth_method = "oauth"` 时有效——它没有可回退的密钥。
登录流程见 [API.md §3.14](./API.md)。

### 4.2 `workspace_capabilities` —— 物化的能力快照

```python
# packages/db/models/workspace_capability.py
from packages.shared.domain.enums import Tier, AutonomyLevel


class WorkspaceCapability(Base):
    __tablename__ = "workspace_capabilities"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    tier: Mapped[Tier] = mapped_column(SAEnum(Tier, name="tier"), nullable=False)
    autonomy_level: Mapped[AutonomyLevel] = mapped_column(
        SAEnum(AutonomyLevel, name="autonomy_level"), default=AutonomyLevel.MANUAL,
    )
    features_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
    )

    __table_args__ = (Index("ix_workspace_capabilities_tier", "tier"),)
```

> 在以下**任一**情形刷新：LLM 配置变更、自主度变更、MCP 服务商开关切换。*（原先的“embeddings 后端环境更新”触发条件已移除——`DIVINE_EMBEDDINGS_BACKEND` 环境变量已不存在。）*

### 4.3 `mcp_providers` —— 按工作区的注册表

```python
# packages/db/models/mcp_provider.py
from packages.shared.domain.enums import McpTransport


class McpProvider(Base, TimestampMixin):
    __tablename__ = "mcp_providers"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    # NULL for bundled/global providers; FK to workspace for user-registered
    workspace_id: Mapped[str | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    # browser-use | playwright | api | postgres | kubernetes | graphql | grpc |
    # appium | mongo | mysql | custom
    endpoint: Mapped[str] = mapped_column(String(1024), nullable=False)
    transport: Mapped[McpTransport] = mapped_column(
        SAEnum(McpTransport, name="mcp_transport"), nullable=False,
    )
    config_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    secrets_json_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    is_default_for_target: Mapped[dict] = mapped_column(JSONB, default=dict)
    # e.g. {"BE_REST": true} → autoroute target_kind BE_REST to this provider

    # NEW (M1d) — provenance/version pins recorded at install or first handshake.
    # See MCP_PLUGINS §13. All four nullable; the resolver writes whichever
    # the transport exposes (stdio → command_pin + optional git_ref;
    # docker/image → image_pin; SSE/WS → version_pin from handshake).
    command_pin: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # e.g. "jirac-mcp@jira-mcp-v2.0.1"
    image_pin: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # e.g. "ghcr.io/divine/postgres-mcp:0.7.1"
    version_pin: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # captured from SSE/WS handshake (server's `serverInfo.version`)
    git_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # for stdio (git) transport — commit SHA or tag

    health_status: Mapped[str] = mapped_column(String(32), default="unknown")
    last_health_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # false = registered but not active in routing (e.g. bundled jirac-mcp before integration connect)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true",
    )

    __table_args__ = (
        Index("ix_mcp_providers_workspace_kind", "workspace_id", "kind"),
        # Postgres treats NULLs as distinct in unique indexes, so bundled rows
        # (workspace_id IS NULL) can repeat the same `name` without collision.
        # If you need to forbid duplicate bundled names, swap to a partial
        # unique index `WHERE workspace_id IS NOT NULL` plus a second partial
        # unique index `(name) WHERE workspace_id IS NULL`.
        UniqueConstraint("workspace_id", "name", name="uq_mcp_providers_workspace_name"),
    )
```

### 4.4 `generator_runs` —— 确定性生成器的可追溯性

```python
import uuid
from sqlalchemy.dialects.postgresql import UUID


class GeneratorRun(Base):
    __tablename__ = "generator_runs"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    # openapi | recorder | heuristic_crawl | prd | url_semantic | mcp_discovery
    input_meta_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    output_case_ids_json: Mapped[list[str]] = mapped_column(JSONB, default=list)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))

    __table_args__ = (
        Index("ix_generator_runs_workspace_source", "workspace_id", "source"),
        Index("ix_generator_runs_created_at", "created_at"),
    )
```

### 4.5 `prompt_versions` —— 版本化提示词

```python
class PromptVersion(Base):
    __tablename__ = "prompt_versions"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False)  # "v1/generate-from-prd"
    version: Mapped[str] = mapped_column(String(32), nullable=False)  # semver
    content: Mapped[str] = mapped_column(Text, nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)  # sha256(content)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("name", "version", name="uq_prompt_versions_name_version"),
        Index("ix_prompt_versions_hash", "hash"),
    )
```

### 4.6 `eval_runs` —— schema 在 v1.0 已存在，UI 在 v1.x

```python
class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    eval_suite_name: Mapped[str] = mapped_column(String(120), nullable=False)
    fixtures_count: Mapped[int] = mapped_column(Integer, nullable=False)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    model_id: Mapped[str] = mapped_column(String(120), nullable=False)
    prompt_version_id: Mapped[str | None] = mapped_column(ForeignKey("prompt_versions.id"))
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    results_json: Mapped[dict] = mapped_column(JSONB, default=dict)

    __table_args__ = (Index("ix_eval_runs_workspace_suite", "workspace_id", "eval_suite_name"),)
```

### 4.7 `code_exports` —— 导出的测试代码

```python
import uuid
from sqlalchemy.dialects.postgresql import UUID


class CodeExport(Base):
    __tablename__ = "code_exports"

    id: Mapped[str] = mapped_column(String(30), primary_key=True, default=cuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False)
    target: Mapped[str] = mapped_column(String(32), nullable=False)  # playwright | cypress | selenium
    exported_code_text: Mapped[str] = mapped_column(Text, nullable=False)
    exported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))

    __table_args__ = (
        Index("ix_code_exports_case_target", "case_id", "target"),
    )
```

---

## 5. 变更的表（差异汇总）

| 表 | 变更 | 说明 |
|-------|--------|-------|
| `test_steps` | + `mcp_provider TEXT NOT NULL DEFAULT 'playwright-mcp'` | 按步骤的 MCP 路由 |
| `test_steps` | + `target_kind ENUM target_kind NOT NULL DEFAULT 'FE_WEB'` | 路由器使用的分类 |
| `target_kind` 枚举 | + `FE_DESKTOP`（迁移 0048；Postgres `ALTER TYPE ... ADD VALUE`，SQLite 不适用） | 桌面测试（M14）→ 可路由到 `computer-use-mcp`/`electron-mcp`/`slint-mcp` |
| `test_steps` | `executable` **不是列**——在领域模型 `TestStep.executable(tier)` 中计算 |
| `agent_sessions` | + `prompt_version_id FK prompt_versions(id) NULL` | 可复现性 |
| `agent_sessions` | + `seed INT NULL` | LLM 确定性 |
| `agent_sessions` | + `temperature FLOAT NULL` | LLM 确定性 |
| `agent_sessions` | + `cost_usd NUMERIC(10,4) NULL` | LiteLLM 成本跟踪 |
| `agent_sessions` | + `provider TEXT NOT NULL` | 多服务商可观测性 |
| `agent_tool_calls` | + `mcp_provider TEXT NULL` | 工具可能经 MCP 路由 |
| `integrations.kind` | 枚举 + `MCP_API, MCP_POSTGRES, MCP_KUBERNETES, MCP_GRAPHQL, MCP_GRPC, MCP_APPIUM, MCP_MONGO, MCP_MYSQL` | （已有：`GITHUB, GITLAB, JENKINS, JIRA, LINEAR, SLACK, MCP_BROWSER_USE, MCP_PLAYWRIGHT, MCP_CUSTOM, OPENAPI`） |
| `document_chunks.embedding` | **已在迁移 0045 中移除**（2026-07-04） | RAG 设计已被智能体优先的流程取代；见 §3.10 |
| `defects` | + `agent_diagnosis_kind ENUM diagnosis_kind NOT NULL DEFAULT 'MANUAL_TRIAGE'` | 驱动自动动作；`MANUAL_TRIAGE` 是 ZERO 层级的默认值 |
| `runs` | + `tier_at_runtime ENUM tier NOT NULL` | 可复现性 |
| `runs` | 经 Redis SETNX（应用层）去重——**没有** Postgres 部分唯一索引 | Postgres 拒绝在部分索引谓词中使用 `NOW()`；见 §3.6 说明 |
| `case_source` 枚举 | + `RECORDER, HEURISTIC_CRAWL`（已有：`MANUAL, AI, MCP, IMPORT`） | 确定性生成器来源 |
| `artifacts.url` | 语义：`s3://`（MinIO/S3）**或** `file://`（单主机卷） | 对 OSS 友好 |
| `workspaces` | + `strict_zero_validation BOOL NOT NULL DEFAULT true` | 按工作区切换 `STEPS_REQUIRE_CODE_IN_ZERO_LLM`（CAPABILITY_TIERS §6.3） |
| `workspaces` | + `mcp_routing_overrides JSONB NOT NULL DEFAULT '{}'` | 工作区范围的 MCP 路由覆盖（MCP_PLUGINS §4.1） |
| `projects` | + `gating_suite_id FK suites(id) NULL` | 为 webhook 门禁固定的 smoke 测试集（M1d-16、M1d-26） |
| `suites` | + `mcp_routing_overrides JSONB NOT NULL DEFAULT '{}'` | 测试集范围的 MCP 路由覆盖（优先于工作区） |
| `suites` | + `deleted_at TIMESTAMPTZ NULL` + 部分索引 `ix_suites_project_active(project_id) WHERE deleted_at IS NULL` | 供 `DELETE /suites/:id` 与 `POST /suites/:id/restore` 使用的软删除墓碑（M1d-4） |
| `test_cases` | + `order_in_suite INT NOT NULL DEFAULT 0`（已建索引） | 驱动测试集内的拖拽排序（M1d-12） |
| `mcp_providers` | + `command_pin / image_pin / version_pin / git_ref`（均为 NULL） | 按 MCP_PLUGINS §13 的来源版本锁定 |
| `mcp_providers` | `workspace_id` → 可为空 | NULL = 内置/全局服务商；NOT NULL = 工作区范围（M1d-1） |
| `mcp_providers` | + `enabled BOOLEAN NOT NULL DEFAULT TRUE` | false = 已注册但在路由中未启用（M1d-1；内置 `jirac-mcp` + `github-mcp` 以 `enabled=false` 播种） |
| `defects` | 部分 UNIQUE `(run_id, test_case_id) WHERE created_by = 'system'` | 防止 `DefectAutoFiler` 在执行器重试时重复归档 |

---

## 6. 枚举

> `packages/shared/domain/enums.py`。使用 Python `enum.StrEnum`（3.11+），因此它们序列化为字符串。

```python
from enum import StrEnum, auto


class Role(StrEnum):
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    QA = "QA"
    VIEWER = "VIEWER"


class CaseSource(StrEnum):
    MANUAL = "MANUAL"
    AI = "AI"
    MCP = "MCP"
    IMPORT = "IMPORT"
    RECORDER = "RECORDER"            # NEW
    HEURISTIC_CRAWL = "HEURISTIC_CRAWL"  # NEW


class Priority(StrEnum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class CaseStatus(StrEnum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    STALE = "STALE"        # migration 0046: MCP retest no longer generates this scenario; re-import reactivates
    DEPRECATED = "DEPRECATED"
    ARCHIVED = "ARCHIVED"


class RunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PASS = "PASS"
    FAIL = "FAIL"
    CANCELLED = "CANCELLED"
    ERROR = "ERROR"


class RunTrigger(StrEnum):
    MANUAL = "MANUAL"
    SCHEDULED = "SCHEDULED"
    CI_PUSH = "CI_PUSH"
    CI_PR = "CI_PR"
    WEBHOOK = "WEBHOOK"
    AGENT = "AGENT"


class StepOutcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    SKIP = "SKIP"
    ERROR = "ERROR"
    PENDING = "PENDING"


class ArtifactKind(StrEnum):
    SCREENSHOT = "SCREENSHOT"
    HAR = "HAR"
    DOM_SNAPSHOT = "DOM_SNAPSHOT"
    VIDEO = "VIDEO"
    CONSOLE_LOG = "CONSOLE_LOG"
    TRACE = "TRACE"
    CUSTOM = "CUSTOM"


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class DefectStatus(StrEnum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"
    WONT_FIX = "WONT_FIX"


class IntegrationKind(StrEnum):
    GITHUB = "GITHUB"
    GITLAB = "GITLAB"
    JENKINS = "JENKINS"
    JIRA = "JIRA"
    LINEAR = "LINEAR"
    SLACK = "SLACK"
    MCP_BROWSER_USE = "MCP_BROWSER_USE"
    MCP_PLAYWRIGHT = "MCP_PLAYWRIGHT"
    MCP_CUSTOM = "MCP_CUSTOM"
    OPENAPI = "OPENAPI"
    # NEW for OSS pivot
    MCP_API = "MCP_API"
    MCP_POSTGRES = "MCP_POSTGRES"
    MCP_KUBERNETES = "MCP_KUBERNETES"
    MCP_GRAPHQL = "MCP_GRAPHQL"
    MCP_GRPC = "MCP_GRPC"
    MCP_APPIUM = "MCP_APPIUM"
    MCP_MONGO = "MCP_MONGO"
    MCP_MYSQL = "MCP_MYSQL"


class AgentSessionKind(StrEnum):
    GENERATION = "GENERATION"
    EXECUTION = "EXECUTION"
    DIAGNOSIS = "DIAGNOSIS"
    CONVERSATION = "CONVERSATION"


class MessageRole(StrEnum):
    USER = "USER"
    AGENT = "AGENT"
    SYSTEM = "SYSTEM"
    TOOL = "TOOL"


class DocumentKind(StrEnum):
    PRD = "PRD"
    OPENAPI = "OPENAPI"
    URL_CRAWL = "URL_CRAWL"
    LINEAR_ISSUE = "LINEAR_ISSUE"
    NOTION_PAGE = "NOTION_PAGE"
    CUSTOM = "CUSTOM"


# NEW enums for OSS pivot
class TargetKind(StrEnum):
    BE_REST = "BE_REST"
    BE_GRAPHQL = "BE_GRAPHQL"
    BE_GRPC = "BE_GRPC"
    FE_WEB = "FE_WEB"
    FE_MOBILE = "FE_MOBILE"
    FE_DESKTOP = "FE_DESKTOP"  # M14: desktop apps — see DESKTOP_TESTING.md
    DATA = "DATA"
    INFRA = "INFRA"
    CUSTOM = "CUSTOM"


class Tier(StrEnum):
    ZERO = "ZERO"
    LOCAL = "LOCAL"
    CLOUD = "CLOUD"


class AutonomyLevel(StrEnum):
    MANUAL = "manual"
    ASSIST = "assist"
    SEMI_AUTO = "semi_auto"
    AUTO = "auto"


class DiagnosisKind(StrEnum):
    REGRESSION = "REGRESSION"
    FLAKE = "FLAKE"
    INFRA = "INFRA"
    SPEC_DRIFT = "SPEC_DRIFT"
    MANUAL_TRIAGE = "MANUAL_TRIAGE"  # ZERO tier rule-based fallback


class McpTransport(StrEnum):
    STDIO = "stdio"
    SSE = "sse"
    WS = "ws"
```

---

## 7. 索引与查询模式

### 7.1 热点查询 → 索引

| 查询 | 索引 |
|-------|-------|
| 按状态列出测试集内的用例 | `ix_test_cases_suite_status (suite_id, status)` |
| 按来源过滤用例 | `ix_test_cases_source (source)` |
| 待硬删除的用例 | `ix_test_cases_deleted_at (deleted_at)` |
| 项目中活跃（未删除）的测试集 | `ix_suites_project_active (project_id) WHERE deleted_at IS NULL` |
| 按 MCP 服务商查步骤（调试路由） | `ix_test_steps_mcp_provider (mcp_provider)` |
| 按目标类型查步骤 | `ix_test_steps_target_kind (target_kind)` |
| 按状态列出项目内的执行 | `ix_runs_project_status (project_id, status)` |
| 按时间排序的最近执行 | `ix_runs_created_at (created_at DESC)` |
| 按层级查执行（容量规划） | `ix_runs_tier (tier_at_runtime)` |
| 一次执行中失败的步骤 | `ix_run_steps_run_outcome (run_id, outcome)` |
| 工作区中未关闭的缺陷 | `ix_defects_workspace_status (workspace_id, status)` |
| 按诊断类型查缺陷（自动动作） | `ix_defects_diagnosis_kind (agent_diagnosis_kind)` |
| 标签过滤 | `ix_case_tags_tag (tag)` |
| 成员关系查询 | `ix_memberships_user_id (user_id)` |
| 审计历史 | `ix_audit_logs_workspace_created (workspace_id, created_at DESC)` |
| 每个工作区的生效 LLM 配置 | `ix_llm_configs_workspace_active (workspace_id, is_active)` |
| 按类型查 MCP 服务商 | `ix_mcp_providers_workspace_kind (workspace_id, kind)` |
| 活跃的 MCP 服务商（路由） | `ix_mcp_providers_active (workspace_id) WHERE enabled = true`（可选的部分索引——路由热路径需要时再加） |
| 生成器执行历史 | `ix_generator_runs_workspace_source (workspace_id, source)` |
| 按服务商查智能体会话 | `ix_agent_sessions_provider (provider)` |
| 测试集内用例的快速重排 | `ix_test_cases_suite_order (suite_id, order_in_suite)` |

#### 部分唯一索引

| 约束 | 定义 | 目的 |
|------------|-----------|---------|
| `uq_defects_auto_dedup` | `UNIQUE ON defects(run_id, test_case_id) WHERE created_by = 'system'` | 防止 `DefectAutoFiler` 在执行器重试时重复归档。同一个 `(run, case)` 对上的手动缺陷仍被允许，因为谓词把它们排除在外。 |

> **为什么 `runs` 去重不用部分唯一索引？**Postgres 拒绝在部分索引的 `WHERE` 子句里引用 `NOW()` / `CURRENT_TIMESTAMP` 这类非 IMMUTABLE 函数，因此像 `WHERE created_at > NOW() - INTERVAL '60 seconds'` 这样的 TTL 式索引无效。执行去重因此在应用层强制实现——见 §3.6 关于 Redis SETNX 模式的说明。

### 7.2 向量检索——已在 0045 中移除

> **已移除。**原计划的按工作区 `document_chunks.embedding` HNSW 索引（以及 RAG 的分块检索查询）从未构建；`embedding` 列本身已在迁移 0045 中移除（2026-07-04）。RAG 设计已被智能体优先的流程取代——IDE 编码智能体通过 MCP 直接读取仓库/PRD 上下文。语义化的**测试用例**检索（`GET /test-cases/search`）不受影响：它通过 `SemanticSearchService` 按需嵌入，不持久化向量。

### 7.3 FTS 回退（ZERO 层级，无嵌入）

在 `documents.title || ' ' || coalesce(document_chunks.content,'')` 上通过 `tsvector` 生成列 + GIN 索引实现 Postgres 全文检索。它放在单独的迁移中，因此在 ZERO 层级即可提供，而无需引入 pgvector 相关操作。

---

## 8. 公开 ID 生成

与之前的做法相同——Postgres 序列，**按工作区、按前缀**：

```sql
CREATE OR REPLACE FUNCTION generate_public_id(prefix TEXT, workspace_id TEXT)
RETURNS TEXT AS $$
DECLARE
  seq_name TEXT := 'pubid_' || replace(workspace_id, '-', '_') || '_' || prefix;
  next_val BIGINT;
BEGIN
  EXECUTE format('CREATE SEQUENCE IF NOT EXISTS %I START 1000', seq_name);
  EXECUTE format('SELECT nextval(%L)', seq_name) INTO next_val;
  RETURN prefix || '-' || next_val;
END;
$$ LANGUAGE plpgsql;
```

服务层封装：

```python
# packages/db/public_id.py
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

async def generate_public_id(db: AsyncSession, prefix: str, workspace_id: str) -> str:
    row = await db.execute(
        text("SELECT generate_public_id(:p, :w) AS pid"),
        {"p": prefix, "w": workspace_id},
    )
    return row.scalar_one()
```

前缀映射：`TC-`（测试用例）、`R-`（执行）、`REQ-`（需求）、`SUIT-`（缺陷）。

---

## 9. 软删除与保留策略

| 表 | 策略 |
|-------|--------|
| `test_cases.deleted_at` | 软删除，保留 30 天后由定时任务硬清理 |
| `suites.deleted_at` | 软删除（经 `confirmCascade=true` 级联）；保留 30 天后由定时任务硬清理（清理器推迟到 M2+） |
| `runs` | 180 天后硬删除（可通过 `DIVINE_RUN_RETENTION_DAYS` 配置） |
| `run_steps`、`artifacts` | 随 `runs` 级联删除；对象存储生命周期单独处理 |
| `defects` | **永不**删除——通过 `status=WONT_FIX` 或 `CLOSED` 关闭 |
| `agent_sessions` 及其子表 | 随工作区级联；无保留上限 |
| `audit_logs` | 仅追加，永不删除（合规要求） |

清理定时任务位于 `apps/worker/tasks/retention.py`（ARQ 定时任务）。

---

## 10. 迁移工作流（Alembic）

```bash
# Generate new migration from model diff
uv run alembic revision --autogenerate -m "add llm_configs and capability tables"

# Inspect generated file in packages/db/alembic/versions/ — DO NOT trust autogen blindly

# Apply
uv run alembic upgrade head

# Rollback one step
uv run alembic downgrade -1

# Show current rev
uv run alembic current
```

**规则：**

1. **先做增量。**加列 → 部署 → 回填 → 切换代码 → 在**下一个**版本删除旧列。如果现有代码仍在读取，不在同一版本删列。
2. **没有影子读取就不要重命名。**加新列、双写、迁移读取方、删除旧列。
3. **枚举变更：**只做 `ADD VALUE`（Postgres 无法在不重建的情况下删除枚举值）。若要删除，请在专门的迁移中用 `op.execute()` 完整重建枚举。
4. ~~**向量维度变更。**~~已过时——`document_chunks.embedding` 已在迁移 0045 中移除；没有持久化向量需要重新定维。
5. **所有 Alembic 文件都人工评审**——自动生成会漏掉 `JSONB` 默认值、`check_constraint`、枚举值新增和 pgvector 索引类型。
6. **延迟外键。**跨越本文档后面才定义的表的外键，必须在两张表都存在**之后**通过后续 Alembic 迁移添加。具体来说：`agent_sessions.prompt_version_id` → `prompt_versions(id)`（见 §3.9 ↔ §4.5）位于迁移 **N+1**，而不在最初的 `agent_sessions` 建表迁移里。本文档为叙述清晰而排序（核心租户 → §3 的执行/智能体核心，§4 的 OSS 转型新增）；迁移顺序应为：先建 `prompt_versions` → 建不带该外键的 `agent_sessions` → 在单独的 revision 中通过 `op.create_foreign_key(...)` 添加外键约束。`eval_runs.prompt_version_id` 同理。

`alembic.ini` 指向 `packages/db/alembic/`；`env.py` 使用异步引擎（`sqlalchemy.ext.asyncio`）。

---

## 11. 种子数据

`packages/db/seed.py` —— 幂等的 Python 脚本。

```bash
uv run python -m packages.db.seed
```

创建名为 **示例零售** 的工作区，结构与之前相同：

- 1 名所有者（`2213858962@qq.com`）、2 名成员（`zhaolei@`、`sunhao@`）
- 1 个项目 **E-commerce Web**
- 4 个测试集、18 个测试用例，混合了所有 `CaseSource` 取值（含 `RECORDER`、`HEURISTIC_CRAWL`）
- 5 次执行（混合 `PASS/FAIL/ERROR`，全部 `tier_at_runtime=ZERO`）
- 3 个缺陷（与设计稿对齐），`agent_diagnosis_kind=MANUAL_TRIAGE`
- 6 条需求 + 可追溯性链接
- **8 个集成**——每个现实中的 `IntegrationKind` 一行。`OPENAPI` **不**作为集成播种（它是文档来源——见下文 §10）：

  | 名称 | 类型 | 状态 |
  |------|------|--------|
  | GitHub (example-retail) | `GITHUB` | 已连接 |
  | GitLab（镜像） | `GITLAB` | 未连接 |
  | Jenkins（内部 CI） | `JENKINS` | 未连接 |
  | Jira (示例零售) | `JIRA` | 已连接 |
  | Linear（产品） | `LINEAR` | 未连接 |
  | Slack (#qa-alerts) | `SLACK` | 已连接 |
  | Playwright MCP（内置） | `MCP_PLAYWRIGHT` | 已连接 |
  | Browser-Use MCP（预发环境） | `MCP_BROWSER_USE` | 未连接 |
- 1 行未生效的 `LLMConfig`（provider=`none`）
- 1 行 `WorkspaceCapability`，tier=`ZERO`，autonomy=`manual`
- 2 行 `McpProvider`：`playwright-mcp`（默认 FE_WEB）+ `api-mcp`（默认 BE_REST），两者 `health_status=unknown`
- 1 个 `PromptVersion` `v1/generate-from-prd` v1.0.0

幂等性：对唯一 slug 使用 `INSERT … ON CONFLICT DO NOTHING`；可安全重复执行。

---

## 12. 加密（AES-GCM）

所有密钥（`llm_configs.api_key_encrypted`、`llm_configs.oauth_tokens_encrypted`、`mcp_providers.secrets_json_encrypted`、`integrations.secrets_encrypted`）都使用 **AES-256-GCM**，配单一的工作区主密钥。

- 密钥来源：环境变量 `DIVINE_ENCRYPTION_KEY`，base64 编码的 32 字节（`base64.urlsafe_b64decode`）。
- 安装时通过 `uv run python -m packages.db.crypto keygen` 生成一次（写入 `.env`）。
- Helm chart：同一环境变量，来源为 `kubernetes.io/secret`。
- 可选 KMS 适配器（v1.x）：`DIVINE_ENCRYPTION_BACKEND=kms` + AWS KMS / GCP KMS 解析器。

```python
# packages/db/crypto.py
from __future__ import annotations
import os, base64
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def _key() -> bytes:
    raw = os.environ.get("DIVINE_ENCRYPTION_KEY")
    if not raw:
        raise RuntimeError("DIVINE_ENCRYPTION_KEY not set (32 bytes base64).")
    key = base64.urlsafe_b64decode(raw)
    if len(key) != 32:
        raise RuntimeError("DIVINE_ENCRYPTION_KEY must decode to 32 bytes.")
    return key


def encrypt(plaintext: str, aad: bytes = b"") -> bytes:
    aes = AESGCM(_key())
    nonce = os.urandom(12)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), aad)
    return nonce + ct  # [nonce(12) | ciphertext+tag]


def decrypt(blob: bytes, aad: bytes = b"") -> str:
    if blob is None:
        raise ValueError("nothing to decrypt")
    aes = AESGCM(_key())
    nonce, ct = blob[:12], blob[12:]
    return aes.decrypt(nonce, ct, aad).decode("utf-8")
```

服务层用法：

```python
# apps/api/src/services/llm_config_service.py
from packages.db.crypto import encrypt, decrypt

async def set_llm_config(db, workspace_id, write: LLMConfigWrite) -> LLMConfigPublic:
    row = await db.scalar(select(LLMConfig).where(LLMConfig.workspace_id == workspace_id))
    if not row:
        row = LLMConfig(workspace_id=workspace_id)
        db.add(row)
    row.provider = write.provider
    row.model = write.model
    row.api_key_encrypted = encrypt(write.api_key, aad=workspace_id.encode())
    row.config_json = write.config
    row.is_active = True
    await db.flush()
    return LLMConfigPublic.model_validate(row)
```

> 注意：`aad`（附加认证数据）绑定到 `workspace_id`，因此复制粘贴到另一个工作区行里的密文会解密失败——一个很小但有用的完整性保护。

---

## 13. 向量维度矩阵——已在 0045 中移除

> **已移除。**本节描述 `document_chunks.embedding` 的按工作区向量维度检查约束。该列已在迁移 0045 中移除（2026-07-04）——RAG 设计已被智能体优先的流程取代——因此没有持久化的向量维度需要约束。（历史上由 §7.2 和 §10 引用；两处同样标记为已移除。）`DIVINE_EMBEDDINGS_BACKEND` 环境变量也已不存在；语义化测试用例检索按需嵌入。

---

## 14. 术语表引用

产品术语（TCM、MCP、执行（Run）、测试集（Suite）、门禁（Gating）、不稳定用例（Flaky）、可追溯性（Traceability）、缺陷（Defect）、产物（Artifact））见 [CLAUDE.md](../CLAUDE.md) §7。层级（Tier）、自主度、MCP 专属术语分别在各自文档中：[CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)、[AUTONOMY.md](./AUTONOMY.md)、[MCP_PLUGINS.md](./MCP_PLUGINS.md)。

---

## 15. 测试智能

迁移 `0047_testing_intelligence` 新增：

- `testing_approach`: `BLACK_BOX | GRAY_BOX | WHITE_BOX`;
- `test_level`: `UNIT | COMPONENT | INTEGRATION | SYSTEM | E2E`;
- 可为空的 `suites.default_testing_approach`；
- 可为空的 `test_cases.testing_approach`、`test_level`、`framework` 和
  `strategy_id`；
- `test_strategies`，含工作区/项目、单调递增的项目版本、
  `DRAFT | APPROVED | SUPERSEDED` 状态、经验证的 JSON 文档、可选的
  智能体会话、创建者/审批者，以及审批时间戳。

`test_cases.strategy_id` 使用 `ON DELETE SET NULL`；项目/工作区的策略
归属级联。通过 `UNIQUE(project_id, version)`，一个项目最多只有一个版本号。
用例的生效方法由 API 依次按用例覆盖、测试集默认值，再到 `BLACK_BOX` 计算。
