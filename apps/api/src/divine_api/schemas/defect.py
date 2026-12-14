"""缺陷请求 + 响应 DTO（docs/API.md §3.6）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from divine_shared.domain.enums import DefectStatus, DiagnosisKind, Severity
from pydantic import BaseModel, ConfigDict, Field, field_validator


class DefectListItem(BaseModel):
    """``GET /defects`` 的列表行（docs/API.md §3.6）。"""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: str
    public_id: str
    workspace_id: str
    title: str
    severity: Severity
    status: DefectStatus
    component: str | None = None
    assignee_id: uuid.UUID | None = None
    run_id: str | None = None
    failure_message: str | None = Field(default=None, validation_alias="stack_trace")
    diagnosis_summary: str | None = Field(default=None, validation_alias="agent_diagnosis")
    diagnosis_confidence: float | None = Field(default=None, validation_alias="agent_confidence")
    agent_diagnosis_kind: DiagnosisKind
    created_by: str
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None


class ExternalIssuePublic(BaseModel):
    """一个已关联的外部跟踪系统工单（Jira/Linear 等）。"""

    model_config = ConfigDict(from_attributes=True)

    provider: str
    external_id: str
    external_url: str
    synced_at: datetime


class DefectDetail(DefectListItem):
    """详情——在列表行基础上增加关联资源的公开 id + 外部工单。"""

    description: str | None = None
    test_case_public_id: str | None = None
    run_public_id: str | None = None
    requirement_public_id: str | None = None
    external_issues: list[ExternalIssuePublic] = Field(default_factory=list)


class DefectTimelineEntry(BaseModel):
    """缺陷历史中一个有序事件（创建 + 每条审计行）。"""

    at: datetime
    action: str
    actor_id: uuid.UUID | None = None


# ---------------------------------------------------------------------------
# M1d-9 写入 DTO（手工提缺陷 + 状态流转）
# ---------------------------------------------------------------------------
#
# 按 docs/API.md §3.6 使用驼峰线上别名。``extra="forbid"``，使笔误
# 抛 422 而不是被悄悄丢弃。服务层负责填充
# ``public_id``（经 ``SUIT`` 序列）+ ``created_by``（``"user:<uuid>"``）
# + ``agent_diagnosis_kind``（默认 ``MANUAL_TRIAGE``）。


_WRITE_CONFIG = ConfigDict(
    populate_by_name=True,
    str_strip_whitespace=True,
    extra="forbid",
)


class DefectCreate(BaseModel):
    """``POST /defects`` 的请求体——手工录入（docs/API.md §3.6）。"""

    model_config = _WRITE_CONFIG

    title: Annotated[str, Field(min_length=1, max_length=255)]
    description: str | None = None
    severity: Severity
    component: str | None = Field(default=None, max_length=120)
    test_case_id: str | None = Field(default=None, alias="testCaseId")
    run_id: str | None = Field(default=None, alias="runId")
    requirement_id: str | None = Field(default=None, alias="requirementId")
    assignee_id: uuid.UUID | None = Field(default=None, alias="assigneeId")


class DefectUpdate(BaseModel):
    """``PATCH /defects/:id`` 的请求体——状态 / 严重级别 / 经办人 / 描述。

    ``force``（默认 ``False``）允许 QA+ 为纠正工作流而覆盖线性状态流转
    （例如真实回归后把 CLOSED 重新打开为 OPEN）。
    不带 ``force`` 时，不允许的流转返回 400
    ``INVALID_STATUS_TRANSITION``。
    """

    model_config = _WRITE_CONFIG

    status: DefectStatus | None = None
    severity: Severity | None = None
    assignee_id: uuid.UUID | None = Field(default=None, alias="assigneeId")
    description: str | None = None
    component: str | None = Field(default=None, max_length=120)
    title: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    force: bool = False

    @field_validator("title", "severity", "status")
    @classmethod
    def reject_null_for_required_fields(cls, value: str | None) -> str:
        # PATCH 可省略这些列但不能显式清空。
        if value is None:
            raise ValueError("Field may be omitted but must not be null")
        return value


class DefectSyncResponse(BaseModel):
    """``POST /defects/:id/sync-external`` 的响应形状。

    M1d-9 交付了端点接口面，但真正的适配器分发在后续 M1d 任务
    （M1d-11..15）中落地。目前任何调用都经规范错误信封返回
    ``501 ADAPTER_NOT_REGISTERED``——该 DTO 是后续任务会填充的
    成功形状。
    """

    defect_id: str
    provider: str
    external_id: str
    external_url: str
    synced_at: datetime
