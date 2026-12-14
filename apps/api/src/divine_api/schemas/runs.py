"""``POST /runs`` 请求 + 响应 DTO（docs/API.md §3.5）。

与 :mod:`divine_api.schemas.run`（读取 DTO）分开成模块，使创建契约
拥有自己聚焦的接口面，别名密集的写入体也不会
与按属性构造的读取 DTO 混在一处。``RunSelectionItem`` 匹配 M1c 前端在接
「立即执行」弹窗时会发送的 ``{caseId, selectedStepIds?}`` 载荷——
选择是列表，因为执行编排器已经支持多用例执行（Task 12）。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from divine_shared.domain.enums import RunStatus, RunTrigger

from divine_api.schemas.run import PlaywrightConfig as PlaywrightConfig


class RunSelectionItem(BaseModel):
    """创建执行选择中的一个 ``{caseId, selectedStepIds?}`` 条目。

    ``selected_step_ids`` 可选——为 ``None`` 时执行器取该用例上
    所有活跃步骤。M1c 把这个可选开关保留在请求信封里，
    以便将来「只重跑失败步骤」的界面能直接接上而不必改动。
    """

    model_config = ConfigDict(populate_by_name=True)

    case_id: str = Field(alias="caseId")
    selected_step_ids: list[str] | None = Field(default=None, alias="selectedStepIds")


class CreateRunBody(BaseModel):
    """``POST /runs`` 请求体。为前端方便混用 snake / camel 别名。"""

    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    project_id: str = Field(alias="projectId")
    name: str = Field(min_length=1, max_length=255)
    selection: list[RunSelectionItem]
    branch: str | None = None
    commit_sha: str | None = Field(default=None, alias="commitSha")
    env: str = "staging"
    trigger: RunTrigger = RunTrigger.MANUAL
    mcp_routing_override: dict[str, str] | None = Field(default=None, alias="mcpRoutingOverride")
    playwright_config: PlaywrightConfig | None = Field(default=None, alias="playwrightConfig")


class CreateSuiteRunBody(BaseModel):
    """``POST /suites/{id}/run`` 请求体——把一个测试集内所有活跃用例作为整体执行。

    所有字段可选：选择由服务端从该测试集的活跃用例推导（按测试集顺序），
    因此调用方只提供执行元数据。``name`` 缺省时
    取测试集名。这是 QA「跑冒烟/回归测试集」的入口——一行执行记录铺开到 N 个用例。
    """

    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)

    # 仪表盘提交时校验门禁仍指向此测试集。普通测试集执行不必提供。
    gating_project_id: str | None = Field(default=None, alias="gatingProjectId")
    name: str | None = Field(default=None, max_length=255)
    branch: str | None = None
    commit_sha: str | None = Field(default=None, alias="commitSha")
    env: str = "staging"
    trigger: RunTrigger = RunTrigger.MANUAL
    mcp_routing_override: dict[str, str] | None = Field(default=None, alias="mcpRoutingOverride")
    playwright_config: PlaywrightConfig | None = Field(default=None, alias="playwrightConfig")


class RerunRunBody(BaseModel):
    """``POST /runs/{id}/rerun`` 的可选请求体，用于选择性或仅重跑失败的步骤。"""

    model_config = ConfigDict(populate_by_name=True)

    case_ids: list[str] | None = Field(default=None, alias="caseIds")
    failed_only: bool = Field(default=False, alias="failedOnly")
    playwright_config: PlaywrightConfig | None = Field(default=None, alias="playwrightConfig")


class RunPublic(BaseModel):
    """``POST /runs`` + ``cancel`` + ``rerun`` 的响应形状。

    按执行列表/详情前端行的需要裁剪，使取消/重跑结果就地渲染，
    无需再跟一次 GET。序列化时别名为 camelCase，
    以匹配 M1b 客户端。
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: str
    public_id: str = Field(serialization_alias="publicId")
    project_id: str = Field(serialization_alias="projectId")
    name: str
    branch: str | None
    commit_sha: str | None = Field(serialization_alias="commitSha")
    env: str
    trigger: RunTrigger
    status: RunStatus
    started_at: datetime | None = Field(serialization_alias="startedAt")
    completed_at: datetime | None = Field(serialization_alias="completedAt")
    duration_ms: int | None = Field(serialization_alias="durationMs")
    total_steps: int = Field(serialization_alias="totalSteps")
    passed_steps: int = Field(serialization_alias="passedSteps")
    failed_steps: int = Field(serialization_alias="failedSteps")
    created_at: datetime = Field(serialization_alias="createdAt")
