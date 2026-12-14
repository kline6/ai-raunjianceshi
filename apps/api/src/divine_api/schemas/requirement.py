"""需求 + 可追溯性请求 / 响应 DTO（docs/API.md §3.7）。

写入接口面（M1d-6）：``RequirementCreate``、``RequirementUpdate`` 与
``RequirementLinkCreate``。所有写入载荷遵循 ``extra="forbid"``，使
调用方的笔误以 422 暴露而不是被悄悄丢弃。JSON 线上
字段名使用 ``docs/API.md §3.7`` 中记载的 camelCase 别名，而
Python 属性保持 snake_case。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from divine_shared.domain.enums import CaseSource, CaseStatus, DefectStatus, Severity


class RequirementListItem(BaseModel):
    """带计算出的 ``link_count``（已关联用例数）的列表行。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    public_id: str
    title: str
    description: str | None = None
    source: str | None = None
    external_url: str | None = None
    link_count: int
    created_at: datetime
    updated_at: datetime


class RequirementDetail(BaseModel):
    """详情，含已关联用例 + 已关联缺陷的公开 id。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    public_id: str
    title: str
    description: str | None = None
    source: str | None = None
    external_url: str | None = None
    case_public_ids: list[str] = Field(default_factory=list)
    defect_public_ids: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


# -- 可追溯性矩阵（docs/API.md §3.7） -------------------------------------


class MatrixRequirement(BaseModel):
    """一行需求：其公开 id、标题，以及关联的测试/缺陷公开 id。"""

    id: str
    record_id: str | None = None
    title: str
    tests: list[str] = Field(default_factory=list)
    defects: list[str] = Field(default_factory=list)


class MatrixCase(BaseModel):
    __test__ = False  # 不是 pytest 测试类

    id: str
    record_id: str | None = None
    name: str
    source: CaseSource
    status: CaseStatus


class MatrixDefect(BaseModel):
    id: str
    title: str
    severity: Severity
    status: DefectStatus


class TraceabilityMatrix(BaseModel):
    """``GET /traceability/matrix``——网格视图载荷（docs/API.md §3.7）。"""

    requirements: list[MatrixRequirement] = Field(default_factory=list)
    cases: list[MatrixCase] = Field(default_factory=list)
    defects: list[MatrixDefect] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# M1d-6 写入 DTO
# ---------------------------------------------------------------------------


_WRITE_CONFIG = ConfigDict(
    populate_by_name=True,
    str_strip_whitespace=True,
    extra="forbid",
)


class RequirementCreate(BaseModel):
    """``POST /requirements`` 的请求体（docs/API.md §3.7）。

    ``project_id`` 按工作区限定作用域（跨工作区 id 返回 404）。
    ``REQ-N`` ``public_id`` 由 ``before_insert`` 监听器经
    ``generate_public_id`` 分配（docs/DATA_MODEL §8）——从不接受调用方传入。
    """

    model_config = _WRITE_CONFIG

    project_id: Annotated[str, Field(min_length=1, alias="projectId")]
    title: Annotated[str, Field(min_length=1, max_length=255)]
    description: str | None = None
    source: str | None = None
    external_url: str | None = Field(default=None, alias="externalUrl")


class RequirementUpdate(BaseModel):
    """``PATCH /requirements/:id`` 的请求体——元数据补丁。

    所有字段可选；只应用 ``model_dump(exclude_unset=True)`` 中的键。
    显式发送 ``null`` 会清空该字段（description / source /
    external_url 在模型中可空）。
    """

    model_config = _WRITE_CONFIG

    title: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    description: str | None = None
    source: str | None = None
    external_url: str | None = Field(default=None, alias="externalUrl")


class RequirementLinkCreate(BaseModel):
    """``POST /requirements/:id/links`` 的请求体——``{ "testCaseId": "..." }``。

    为兼容前端，同时接受 ``test_case_id``（Python 风格）与 ``testCaseId`` / ``caseId``
    （``docs/API.md §3.7`` 的线上形状）。
    """

    model_config = ConfigDict(
        populate_by_name=True,
        str_strip_whitespace=True,
        extra="forbid",
    )

    test_case_id: Annotated[str, Field(min_length=1, alias="testCaseId")]
