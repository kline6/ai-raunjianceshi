"""生命周期 ingest 端点的请求/响应 schema（第 2 阶段）。

Divine 生命周期（``divine test``）自己执行测试。用例在执行前
发布，结果可按测试逐个追加，最后定稿；
老旧客户端仍可在一次请求中发布已完成的执行。此路径上
不涉及 ARQ 执行。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from divine_shared.domain.enums import TestingApproach, TestLevel


class _Camel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, from_attributes=True)


# --------------------------------------------------------------------------- #
# 批量导入（用例 + 步骤）
# --------------------------------------------------------------------------- #
class IngestStep(_Camel):
    order: int
    action: str
    expected: str
    code: str | None = None


class IngestCase(_Camel):
    source_ref: str = Field(alias="sourceRef")
    # ``name`` 是遗留/兼容字段（历史上是生成的函数
    # slug）。发布方**应**同时发送 ``title``（人类可读展示标题）与
    # ``slug``（技术键）；缺失时服务端会从 ``name`` 推导
    # ——前端从不做人性化处理。
    name: str
    title: str | None = None
    slug: str | None = None
    description: str | None = None
    preconditions: str | None = None
    # 用例来源。生命周期/MCP 发布方发送 "MCP"；通用导入器
    # （TestRail、JIRA、文件）不传，回退为 IMPORT。任何未知值
    # 同样降级为 IMPORT，使该枚举保持权威。
    source: str | None = None
    priority: str = "P2"  # P1 | P2 | P3
    category: str | None = None
    tags: list[str] = Field(default_factory=list)
    automation_file_path: str | None = Field(default=None, alias="automationFilePath")
    automation_code: str | None = Field(default=None, alias="automationCode")
    generated_by: str | None = Field(default=None, alias="generatedBy")
    testing_approach: TestingApproach | None = Field(default=None, alias="testingApproach")
    test_level: TestLevel | None = Field(default=None, alias="testLevel")
    framework: str | None = None
    strategy_id: str | None = Field(default=None, alias="strategyId")
    strategy_ref: str | None = Field(default=None, alias="strategyRef")
    steps: list[IngestStep] = Field(default_factory=list)


class BulkImportBody(_Camel):
    # 要么给显式项目 id，要么给一个 slug（+ 展示名），由服务端
    # 在调用者工作区中解析/创建——像黑盒流水线那样的发布方
    # 有凭证但还没有项目。
    project_id: str = Field(default="", alias="projectId")
    project_slug: str = Field(default="", alias="projectSlug")
    project_name: str = Field(default="", alias="projectName")
    suite_name: str = Field(alias="suiteName")
    mode: str = "backend"  # backend | frontend | desktop -> target_kind / 服务商默认值
    # 覆盖该模式的默认服务商。桌面测试集需要它：FE_DESKTOP
    # 默认走屏幕级自动化，而 Slint 或 Electron 应用是
    # 通过各自的桥来接管的。
    mcp_provider: str = Field(default="", alias="mcpProvider")
    cases: list[IngestCase] = Field(default_factory=list)
    # 复测变更检测：把本测试集中源自 MCP、但当前这代生成
    # 已不再产出的用例标记为 STALE（重新导入会重新激活）。
    mark_stale: bool = Field(default=False, alias="markStale")


class ImportedCase(_Camel):
    source_ref: str = Field(alias="sourceRef")
    case_id: str = Field(alias="caseId")
    public_id: str = Field(alias="publicId")
    created: bool


class BulkImportResult(_Camel):
    suite_id: str = Field(alias="suiteId")
    # 解析出的目标项目——让以 slug 发布客户端能把该 id 持久化
    # 到自己的配置里，使下一次执行变成带显式 id 的复测。
    project_id: str = Field(default="", alias="projectId")
    imported: list[ImportedCase] = Field(default_factory=list)
    # 新标记为 STALE 的用例公开 id（仅 markStale=true 时返回）。
    stale: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 项目绑定解析/修复（面向发布方，API 密钥认证）
# --------------------------------------------------------------------------- #
class ResolveProjectBody(_Camel):
    project_id: str = Field(default="", alias="projectId")
    project_slug: str = Field(default="", alias="projectSlug")
    project_name: str = Field(default="", alias="projectName")


class ProjectCandidate(_Camel):
    id: str
    slug: str
    name: str


class ResolveProjectResult(_Camel):
    # valid    —— projectId 存在于调用者工作区
    # repaired —— id 缺失/过期，但恰好有一个项目匹配 slug/name
    # missing  —— 无（唯一）匹配；调用方必须失败或显式重建
    status: str
    project_id: str = Field(default="", alias="projectId")
    matched_by: str = Field(default="", alias="matchedBy")  # id | slug | name
    candidates: list[ProjectCandidate] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# runs/ingest（已完成的执行）
# --------------------------------------------------------------------------- #
class IngestRunStep(_Camel):
    order: int
    type: str = "action"
    description: str = Field(default="", max_length=16_384)
    outcome: str = "PASSED"  # PASSED | FAILED | SKIPPED | ERROR
    duration_ms: int | None = Field(default=None, alias="durationMs")
    screenshot: str = Field(default="", max_length=4_096)
    screenshot_size_bytes: int = Field(default=0, alias="screenshotSizeBytes")


class IngestArtifact(_Camel):
    kind: str = Field(max_length=64)  # VIDEO | SCREENSHOT | CONSOLE_LOG | ...
    url: str = Field(max_length=4_096)  # 已解析好的 file:// 或 s3:// 位置
    mime_type: str = Field(default="application/octet-stream", alias="mimeType", max_length=255)
    size_bytes: int = Field(default=0, alias="sizeBytes")


class IngestResult(_Camel):
    name: str = Field(default="", max_length=255)
    slug: str = Field(default="", max_length=255)
    source_ref: str = Field(default="", alias="sourceRef", max_length=2_048)
    outcome: str = Field(default="PASSED", max_length=32)
    duration_ms: int = Field(default=0, alias="durationMs")
    error: str = Field(default="", max_length=1_000_000)
    # 来自生命周期分类器的结构化失败类别（selector_changed、
    # endpoint_not_found、auth_failure……）。存于 run_step.state_snapshot。
    failure_kind: str = Field(default="", alias="failureKind", max_length=128)
    stdout: str = Field(default="", max_length=1_000_000)
    stderr: str = Field(default="", max_length=1_000_000)
    steps: list[IngestRunStep] = Field(default_factory=list, max_length=500)
    artifacts: list[IngestArtifact] = Field(default_factory=list, max_length=100)


class RunIngestBody(_Camel):
    # 首次请求时为空：服务端会创建一次 RUNNING 执行。发布方
    # 随后可用返回的 id 逐个发送结果，在 UI 中始终只保留一次
    # 执行，而无需把所有产物在本地留到测试集结束。
    # 较早的发布方两个字段都不传，保留原来的单次请求
    # 行为（在一次请求中创建 + 追加全部结果 + 定稿）。
    run_id: str = Field(default="", alias="runId")
    finalize: bool = True
    project_id: str = Field(default="", alias="projectId")
    project_slug: str = Field(default="", alias="projectSlug")
    project_name: str = Field(default="", alias="projectName")
    suite_name: str = Field(alias="suiteName")
    name: str
    env: str = "staging"
    branch: str | None = None
    commit_sha: str | None = Field(default=None, alias="commitSha")
    coverage_summary: dict[str, object] | None = Field(default=None, alias="coverageSummary")
    results: list[IngestResult] = Field(default_factory=list, max_length=500)


class RunIngestResult(_Camel):
    run_id: str = Field(alias="runId")
    project_id: str = Field(default="", alias="projectId")
    status: str
    total: int
    passed: int
    failed: int
