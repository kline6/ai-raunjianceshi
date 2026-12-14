"""API 服务层返回的响应 DTO。

它们刻意与 SQLAlchemy ORM 模型分离：服务层把
ORM 行 -> DTO 做映射，使 HTTP 边界永不泄漏 ORM 内部细节（懒加载
触发、加密列、关系对象）。``from_attributes=True``（经由
:class:`~divine_shared.domain.base.DomainModel`）使 DTO 可以直接由
ORM 行构建：``Dto.model_validate(row)``。

安全说明：:class:`IntegrationOut` 有意 **省略** ``secrets_encrypted``
—— 该字段在 DTO 上根本不存在，因此永远不会被序列化到
线上。见 ``IntegrationService``。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field

from divine_shared.domain.base import DomainModel
from divine_shared.domain.enums import (
    ArtifactKind,
    CaseSource,
    CaseStatus,
    DefectStatus,
    DiagnosisKind,
    DocumentKind,
    IntegrationKind,
    Priority,
    RunStatus,
    RunTrigger,
    Severity,
    StepOutcome,
    TargetKind,
    TestingApproach,
    TestLevel,
)


class WorkspaceOut(DomainModel):
    id: str
    slug: str
    name: str
    region: str
    created_at: datetime
    updated_at: datetime


class ProjectOut(DomainModel):
    id: str
    workspace_id: str
    slug: str
    name: str
    description: str | None = None
    gating_suite_id: str | None = None
    default_mcp_routing: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class SuiteOut(DomainModel):
    id: str
    project_id: str
    name: str
    description: str | None = None
    order: int
    default_testing_approach: TestingApproach | None = None
    created_at: datetime
    updated_at: datetime


class TestStepOut(DomainModel):
    __test__ = False  # 不是 pytest 测试类

    id: str
    case_id: str
    order: int
    action: str
    expected: str
    code: str | None = None
    data: dict[str, Any] | None = None
    mcp_provider: str
    target_kind: TargetKind


class TestCaseOut(DomainModel):
    __test__ = False  # 不是 pytest 测试类

    id: str
    suite_id: str
    public_id: str
    # ``name`` = 遗留技术字段；UI 渲染 ``title``；``slug`` 是
    # 技术键（docs/DATA_MODEL.md §3.4）。
    name: str
    title: str
    slug: str | None = None
    description: str | None = None
    preconditions: str | None = None
    source: CaseSource
    status: CaseStatus
    priority: Priority
    owner_id: uuid.UUID | None = None
    testing_approach: TestingApproach | None = None
    test_level: TestLevel | None = None
    framework: str | None = None
    strategy_id: str | None = None
    created_at: datetime
    updated_at: datetime
    diff_threshold: int | None = None
    dataset_schema: list[str] | None = None
    dataset_rows: list[dict[str, Any]] | None = None


class TestCaseDetailOut(TestCaseOut):
    __test__ = False  # 不是 pytest 测试类

    steps: list[TestStepOut] = Field(default_factory=list)


class RequirementOut(DomainModel):
    id: str
    project_id: str
    public_id: str
    title: str
    description: str | None = None
    source: str | None = None
    external_url: str | None = None
    created_at: datetime
    updated_at: datetime


class TraceabilityRow(DomainModel):
    """可追溯性矩阵中的一行需求，含它关联的用例 id。"""

    requirement_id: str
    public_id: str
    title: str
    case_ids: list[str] = Field(default_factory=list)
    covered: bool


class TraceabilityMatrixOut(DomainModel):
    project_id: str
    rows: list[TraceabilityRow] = Field(default_factory=list)


class RunListOut(DomainModel):
    id: str
    public_id: str
    project_id: str
    name: str
    branch: str | None = None
    commit_sha: str | None = None
    env: str
    trigger: RunTrigger
    status: RunStatus
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = None
    created_at: datetime
    updated_at: datetime


class RunOut(RunListOut):
    total_steps: int
    passed_steps: int
    failed_steps: int


class ArtifactOut(DomainModel):
    id: str
    run_step_id: str
    kind: ArtifactKind
    url: str
    size_bytes: int
    mime_type: str
    created_at: datetime


class SignedUrlOut(DomainModel):
    """某个产物对象的预签名下载 URL。"""

    artifact_id: str
    url: str
    expires_in: int


class DefectOut(DomainModel):
    id: str
    public_id: str
    workspace_id: str
    title: str
    description: str | None = None
    severity: Severity
    status: DefectStatus
    component: str | None = None
    assignee_id: uuid.UUID | None = None
    test_case_id: str | None = None
    run_id: str | None = None
    requirement_id: str | None = None
    agent_diagnosis_kind: DiagnosisKind
    created_at: datetime
    updated_at: datetime


class IntegrationOut(DomainModel):
    """已抹除密钥的集成视图。

    ``secrets_encrypted`` 有意缺席 —— 它永不被序列化。布尔
    ``has_secrets`` 开关告诉 UI 是否已配置密钥，
    而不暴露密钥本身。
    """

    id: str
    workspace_id: str
    kind: IntegrationKind
    name: str
    config: dict[str, Any]
    status: str
    has_secrets: bool
    last_synced_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DocumentOut(DomainModel):
    id: str
    workspace_id: str
    kind: DocumentKind
    source: str
    title: str
    content_hash: str
    indexed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


# -- 分析统计 ------------------------------------------------------------


class KpiOut(DomainModel):
    project_id: str
    period: str
    total_runs: int
    pass_rate: float
    total_cases: int
    open_defects: int


class PassRateOut(DomainModel):
    project_id: str
    period: str
    pass_rate: float
    sample_size: int


class CoverageOut(DomainModel):
    project_id: str
    total_requirements: int
    covered_requirements: int
    coverage_rate: float


class FlakyCaseOut(DomainModel):
    __test__ = False  # 不是 pytest 测试类

    case_id: str = Field(alias="caseId")
    public_id: str = Field(alias="publicId")
    flake_rate: float = Field(alias="flakeRate")
    sample_size: int = Field(alias="sampleSize")


class HeatmapCellOut(DomainModel):
    case_id: str
    public_id: str
    outcomes: list[StepOutcome] = Field(default_factory=list)


class HeatmapOut(DomainModel):
    project_id: str
    period: str
    cells: list[HeatmapCellOut] = Field(default_factory=list)


class ReadinessOut(DomainModel):
    project_id: str
    score: float
    pass_rate: float
    coverage_rate: float
    open_critical_defects: int
    ready: bool
