"""执行 / 执行步骤 / 日志 / 产物响应 DTO（docs/API.md §3.5）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field, field_validator
from divine_shared.domain.enums import (
    ArtifactKind,
    RunStatus,
    StepOutcome,
)
from divine_shared.schemas.responses import RunListOut


class PlaywrightConfig(BaseModel):
    """Playwright 测试执行器的执行设置（无头、录制、高亮）。"""

    model_config = ConfigDict(populate_by_name=True)

    headless: bool = True
    screenshot: Literal["off", "only-on-failure", "on"] = "only-on-failure"
    video: Literal["off", "retain-on-failure", "on"] = "off"
    video_quality: Literal["360p", "480p", "720p", "1080p"] = Field(
        default="1080p", alias="videoQuality"
    )
    highlight_steps: bool = Field(default=False, alias="highlightSteps")
    clean_session_between_cases: bool = Field(default=True, alias="cleanSessionBetweenCases")
    prevent_sleep: bool = Field(
        default=False,
        alias="preventSleep",
        description=(
            "Keep the host running the runner awake during the run. Has no effect "
            "on the viewer's machine or in docker/server deployments."
        ),
    )


class RunSummary(BaseModel):
    """一次执行的步骤结果汇总。"""

    total_steps: int
    passed_steps: int
    failed_steps: int
    duration_ms: int | None = None


class RunListItem(RunListOut):
    """``GET /runs`` 的列表行（docs/API.md §3.5）。"""

    summary: RunSummary | None = None


class RunCaseSummary(BaseModel):
    """一次执行中某个计划用例的摘要（M1-15b）。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    case_id: str
    case_public_id: str
    case_title: str
    total_steps: int = 0


class RunDetail(RunListItem):
    """``GET /runs/:id`` 的详情——增加计算出的摘要。"""

    summary: RunSummary
    coverage_summary: dict[str, object] | None = None
    cases: list[RunCaseSummary] = Field(default_factory=list)
    playwright_config: PlaywrightConfig | None = Field(default=None, alias="playwrightConfig")
    error_message: str | None = Field(default=None, alias="errorMessage")


class RunStepPublic(BaseModel):
    """一个执行步骤，含其结果 + 关联用例公开 id（docs/API.md §3.5）。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    run_id: str
    case_id: str
    case_public_id: str
    # 用例的遗留技术键（为兼容保留；可能是 slug）。
    case_name: str = ""
    # 用例的人类可读展示标题（``test_cases.title``）——执行
    # 详情把它渲染为用例标题。绝不是 slug。
    case_title: str = ""
    step_order: int
    outcome: StepOutcome
    # 人类可读的步骤指令 + 类型，记录在 ``state_snapshot`` 中。
    # ``title`` 是动作/断言语句；``type`` ∈ action | assertion |
    # navigation | wait | api。步骤没有快照（后端）时为空或 "action"。
    title: str = ""
    type: str = "action"
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration_ms: int | None = None
    error_message: str | None = None
    # 步骤工具返回的内容。诊断型步骤（一次事件记录、一次
    # 树 dump）把全部答案放在这里，因此把它从响应里去掉
    # 会让该步骤看起来什么都没做。
    stdout: str | None = None


class StateChangePublic(BaseModel):
    """回放步骤中一处键级状态变更（M5-1）。"""

    model_config = ConfigDict(populate_by_name=True)

    path: str
    op: str = Field(description="新增 | 删除 | 变更")
    before: str | None = None
    after: str | None = None


class RunReplayStep(BaseModel):
    """时间旅行回放中的一个步骤，含其相对前一步的状态增量。"""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    step_order: int = Field(serialization_alias="stepOrder")
    case_public_id: str = Field(serialization_alias="casePublicId")
    outcome: StepOutcome
    duration_ms: int | None = Field(default=None, serialization_alias="durationMs")
    started_at: datetime | None = Field(default=None, serialization_alias="startedAt")
    error_message: str | None = Field(default=None, serialization_alias="errorMessage")
    state_snapshot: dict[str, object] | None = Field(
        default=None, serialization_alias="stateSnapshot"
    )
    delta: list[StateChangePublic] = Field(default_factory=list)


class RunReplayResponse(BaseModel):
    """``GET /runs/:id/replay``——有序步骤 + 每步状态增量（M5-1）。"""

    model_config = ConfigDict(populate_by_name=True)

    run_id: str = Field(serialization_alias="runId")
    steps: list[RunReplayStep] = Field(default_factory=list)


class RunLogItem(BaseModel):
    """该页中一条持久化的 ``run_step_logs`` 行（M1c）。

    ``message`` 是编排器发布的 JSON 编码事件载荷——
    前端在收到时反序列化，以匹配实时 socket 流。
    """

    model_config = ConfigDict(populate_by_name=True)

    seq: int
    level: str
    message: str
    created_at: datetime = Field(serialization_alias="createdAt")

    @field_validator("created_at", mode="after")
    @classmethod
    def _ensure_utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class RunLogPage(BaseModel):
    """执行持久化日志流的一个游标分页切片（M1c）。"""

    model_config = ConfigDict(populate_by_name=True)

    items: list[RunLogItem] = Field(default_factory=list)
    next_cursor: int = Field(serialization_alias="nextCursor")
    has_more: bool = Field(serialization_alias="hasMore")


class ArtifactMetadata(TypedDict, total=False):
    """与产物一并存储的元数据载荷（如双阶段截图）。"""

    phase: Literal["before", "after"]
    highlight: bool
    selector: str | None


class ArtifactPublic(BaseModel):
    """``GET /runs/:id/artifacts`` 中的一个产物（docs/API.md §3.5）。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: str
    run_step_id: str
    kind: ArtifactKind
    size_bytes: int
    mime_type: str
    created_at: datetime
    metadata: ArtifactMetadata | None = Field(default=None, validation_alias="metadata_json")


class CaseArtifactPublic(BaseModel):
    """某测试用例跨其所有执行的历史产物记录。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: str
    run_id: str = Field(serialization_alias="runId")
    run_public_id: str = Field(serialization_alias="runPublicId")
    run_status: RunStatus | None = Field(default=None, serialization_alias="runStatus")
    run_date: datetime = Field(serialization_alias="runDate")
    run_step_id: str = Field(serialization_alias="runStepId")
    step_order: int = Field(serialization_alias="stepOrder")
    step_title: str | None = Field(default=None, serialization_alias="stepTitle")
    kind: ArtifactKind
    size_bytes: int = Field(serialization_alias="sizeBytes")
    mime_type: str = Field(serialization_alias="mimeType")
    created_at: datetime = Field(serialization_alias="createdAt")
    metadata: ArtifactMetadata | None = Field(
        default=None, serialization_alias="metadata", validation_alias="metadata_json"
    )


class CaseRunPublic(BaseModel):
    """执行过某测试用例的历史执行摘要。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: str
    public_id: str = Field(serialization_alias="publicId")
    status: RunStatus | None = None
    created_at: datetime = Field(serialization_alias="createdAt")
    started_at: datetime | None = Field(default=None, serialization_alias="startedAt")
    completed_at: datetime | None = Field(default=None, serialization_alias="completedAt")
    playwright_config: PlaywrightConfig | None = Field(
        default=None, serialization_alias="playwrightConfig"
    )


class ArtifactSignedUrl(BaseModel):
    """``GET /runs/:id/artifacts/:artifactId``——预签名下载 URL（M1c）。

    M1a 桩会随产物 id + scheme 一起返回占位 URL；
    M1c 把它换成真实的 S3 / MinIO 预签名 + 产物的 MIME 类型，
    使前端能决定如何渲染响应（内联图片还是下载）。
    """

    model_config = ConfigDict(populate_by_name=True)

    url: str
    expires_in_seconds: int = Field(serialization_alias="expiresInSeconds")
    kind: ArtifactKind
    mime_type: str = Field(serialization_alias="mimeType")


class RunsSummary(BaseModel):
    """``GET /runs/summary``——Runs 仪表盘汇总栏的计数。

    字段别名是 camelCase，以匹配 M1b 前端客户端。
    ``failed`` 合并 ``FAIL`` + ``ERROR``；``avg_duration_ms`` 是非空时长上的
    工作区加权平均。
    """

    model_config = ConfigDict(populate_by_name=True)

    active: int = Field(description="当前处于 RUNNING 状态的执行")
    today: int = Field(description="自 00:00 UTC 以来创建的执行")
    passed: int
    failed: int = Field(description="失败 + 错误")
    avg_duration_ms: int = Field(alias="avgDurationMs")
    queued: int
    interrupted: int = Field(default=0, description="处于 INTERRUPTED 状态的执行")


class NetworkEvent(BaseModel):
    """一次执行期间捕获的一个网络事件（源自 HAR，M1c）。"""

    model_config = ConfigDict(populate_by_name=True)

    method: str
    path: str
    status: int
    duration_ms: int = Field(alias="durationMs")
    started_at: datetime = Field(alias="startedAt")


class RunNetworkResponse(BaseModel):
    """``GET /runs/:id/network``——有界网络事件列表（M1b 桩）。"""

    items: list[NetworkEvent] = Field(default_factory=list)
