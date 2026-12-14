"""测试用例 + 步骤的请求 / 响应 DTO（docs/API.md §3.3）。

``TestStepPublic.executable`` 是普通字段——不是 Pydantic 计算属性——
由路由根据步骤形状与工作区就绪状态设置。

M1d-2 写入 DTO（:class:`TestCaseCreate`、:class:`TestCaseUpdate`、
:class:`StepCreate`、:class:`StepReplace`、:class:`StepAppend`、
:class:`StepReorderRequest`）遵循 ``extra="forbid"``，使 API 拒绝
未知字段而不是悄悄丢弃——调用方的笔误变成醒目的 422，
而不是被吞掉的写入。JSON 线上字段名使用
``docs/API.md §3.3`` 中记载的 camelCase 别名，而 Python 属性
保持 snake_case。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag
from divine_shared.domain.enums import (
    CaseSource,
    CaseStatus,
    Priority,
    TargetKind,
    TestingApproach,
    TestLevel,
)


class TestStepPublic(BaseModel):
    __test__ = False  # 不是 pytest 测试类

    model_config = ConfigDict(from_attributes=True)

    id: str
    case_id: str
    order: int
    action: str
    expected: str
    code: str | None = None
    data: dict[str, Any] | None = None
    mcp_provider: str
    target_kind: TargetKind
    executable: bool


class TestCaseListItem(BaseModel):
    """列表行——仅元数据，不含步骤（docs/API.md §3.3）。"""

    __test__ = False  # 不是 pytest 测试类

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: str
    suite_id: str
    public_id: str
    # 遗留技术字段——为兼容保留在线上。界面渲染
    # ``title``；``slug`` 是技术键（docs/DATA_MODEL.md §3.4）。
    name: str
    title: str
    slug: str | None = None
    description: str | None = None
    source: CaseSource
    status: CaseStatus
    priority: Priority
    owner_id: uuid.UUID | None = None
    testing_approach: TestingApproach | None = None
    effective_testing_approach: TestingApproach = TestingApproach.BLACK_BOX
    test_level: TestLevel | None = None
    framework: str | None = None
    strategy_id: str | None = None
    # 反规范化的最近执行结果（PASS/FAIL/ERROR）——使用例树能
    # 在不加载每个用例全部执行的情况下算出「失败中」筛选/计数。
    last_run_result: str | None = None
    created_at: datetime
    updated_at: datetime


class TestCaseDetail(TestCaseListItem):
    """详情——增加步骤（含 ``executable``）+ 标签。"""

    __test__ = False  # 不是 pytest 测试类

    preconditions: str | None = None
    steps: list[TestStepPublic] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    # 阶段 2（生命周期摄取）：自动化来源 + 反规范化的最近执行。
    automation_file_path: str | None = None
    automation_code: str | None = None  # 完整生成的源码——驱动 Web 的代码标签页
    last_run_id: str | None = None  # 反规范化的最近执行——驱动 Web 的结果视图
    last_run_result: str | None = None
    last_run_at: datetime | None = None
    last_duration_ms: int | None = None
    # M12-3：按用例覆盖像素差异阈值（0-255）。NULL 表示
    # ScreenshotDiffViewer 回退到它的客户端默认值。
    diff_threshold: int | None = None
    dataset_schema: list[str] | None = Field(default=None, alias="datasetSchema")
    dataset_rows: list[dict[str, Any]] | None = Field(default=None, alias="datasetRows")


# ---------------------------------------------------------------------------
# M1d-2 写入 DTO
# ---------------------------------------------------------------------------
#
# 按 docs/API.md §3.3，请求载荷使用 camelCase JSON 别名。它们保留
# ``extra="forbid"``，使未知字段抛 422 而不是被悄悄
# 吞掉。每个写入 DTO 都严格最小化——服务层负责填充
# 服务端拥有的字段（``public_id``、``order_in_suite`` 位置、审计
# 归属）。


_WRITE_CONFIG = ConfigDict(
    populate_by_name=True,
    str_strip_whitespace=True,
    extra="forbid",
)


class StepCreate(BaseModel):
    """一个 :class:`TestCaseCreate` / :class:`StepReplace` 载荷内的步骤。

        ``order`` 若提供则采用；否则服务层按数组顺序分配从 1 开始的
        连续位置。手写的散文式步骤可省略 ``code``；
        经校验的工作区 LLM 会在执行时翻译它们。
    """

    __test__ = False  # 不是 pytest 测试类

    model_config = _WRITE_CONFIG

    action: Annotated[str, Field(min_length=1)]
    expected: str = ""
    code: str | None = None
    data: dict[str, Any] | None = None
    mcp_provider: Annotated[str, Field(min_length=1, alias="mcpProvider")]
    target_kind: TargetKind = Field(default=TargetKind.FE_WEB, alias="targetKind")
    order: int | None = Field(default=None, ge=0)


class StepAppend(StepCreate):
    """``POST /test-cases/:id/steps`` 的请求体形状——``order`` 始终忽略。

        此处 ``action`` **可以**为空：Web 的 StepEditor 会追加一个空白草稿
        步骤供用户填写后再保存。完整替换（PATCH）
        会重新校验完整性——空步骤只是草稿时无法执行。
    """

    __test__ = False  # 不是 pytest 测试类

    action: Annotated[str, Field(min_length=0)]


class TestCaseCreate(BaseModel):
    """``POST /test-cases`` 的请求体（docs/API.md §3.3——示例请求）。"""

    __test__ = False  # 不是 pytest 测试类

    model_config = _WRITE_CONFIG

    suite_id: Annotated[str, Field(min_length=1, alias="suiteId")]
    name: Annotated[str, Field(min_length=1, max_length=255)]
    description: str | None = None
    preconditions: str | None = None
    priority: Priority = Priority.P2
    status: CaseStatus = CaseStatus.ACTIVE
    source: CaseSource = CaseSource.MANUAL
    testing_approach: TestingApproach | None = Field(default=None, alias="testingApproach")
    test_level: TestLevel | None = Field(default=None, alias="testLevel")
    framework: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    strategy_id: str | None = Field(default=None, alias="strategyId")
    steps: list[StepCreate] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    dataset_schema: list[str] | None = Field(default=None, alias="datasetSchema")
    dataset_rows: list[dict[str, Any]] | None = Field(default=None, alias="datasetRows")


class TestCaseUpdate(BaseModel):
    """``PATCH /test-cases/:id`` 的请求体——元数据 + 标签替换。

        所有字段可选；只应用 ``model_dump(exclude_unset=True)`` 中的键。
        标签若提供，则整体替换现有集合。
    """

    __test__ = False  # 不是 pytest 测试类

    model_config = _WRITE_CONFIG

    name: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    title: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    description: str | None = None
    preconditions: str | None = None
    status: CaseStatus | None = None
    priority: Priority | None = None
    testing_approach: TestingApproach | None = Field(default=None, alias="testingApproach")
    test_level: TestLevel | None = Field(default=None, alias="testLevel")
    framework: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    strategy_id: str | None = Field(default=None, alias="strategyId")
    tags: list[str] | None = None
    # M12-3：按用例覆盖像素差异阈值。`null` 清空
    # 该覆盖（回退到查看器的客户端默认值）；省略表示
    # 不改动，与本 DTO 上其他可选字段一致。
    diff_threshold: Annotated[int, Field(ge=0, le=255)] | None = Field(
        default=None, alias="diffThreshold"
    )
    dataset_schema: list[str] | None = Field(default=None, alias="datasetSchema")
    dataset_rows: list[dict[str, Any]] | None = Field(default=None, alias="datasetRows")


class StepReplace(BaseModel):
    """``PATCH /test-cases/:id/steps`` 的请求体——原子替换。

        接受与编辑器发送相同的形状：``action`` 为空的步骤是
        用户草稿（永不可执行），按原样存储。执行该用例
        仍需经校验的工作区 LLM；持久化的空草稿
        若不先补全会于执行时失败。
    """

    __test__ = False  # 不是 pytest 测试类

    model_config = _WRITE_CONFIG

    steps: list[StepAppend] = Field(default_factory=list)


class StepReorderRequest(BaseModel):
    """``PATCH /test-cases/:id/steps/reorder`` 的请求体（docs/API.md §3.3）。"""

    __test__ = False  # 不是 pytest 测试类

    model_config = _WRITE_CONFIG

    step_ids_in_order: list[str] = Field(alias="stepIdsInOrder", default_factory=list)


# ---------------------------------------------------------------------------
# M1d-7 批量更新 DTO
# ---------------------------------------------------------------------------
#
# ``POST /test-cases/bulk-update`` 接受以 ``action`` 为判别器的联合类型。
# 每个变体校验自己的 ``payload``，使未知 / 形状错误的载荷
# 在服务层开启事务之前就变成 Pydantic 422。100 个 id 的
# 上限放在 ``ids`` 上，使超大请求体在解析阶段也立即短路——
# 路由仍通过包装 ValidationError 把它呈现为标准的 ``BULK_LIMIT_EXCEEDED`` 400
# （见 ``BULK_LIMIT`` 常量）。


class BulkAction(StrEnum):
    """:class:`BulkUpdateRequest` 的判别器取值。"""

    DELETE = "delete"
    MOVE_TO_SUITE = "move_to_suite"
    SET_PRIORITY = "set_priority"
    ADD_TAGS = "add_tags"
    REMOVE_TAGS = "remove_tags"
    BATCH_REPLACE_DATA = "batch_replace_data"
    BATCH_BIND_VARIABLE = "batch_bind_variable"


# docs/API.md §3.3 规定的硬上限。唯一事实来源——路由
# 在 ``BULK_LIMIT_EXCEEDED`` 错误信封中把它具体化。
BULK_LIMIT: int = 100


class _BulkDeletePayload(BaseModel):
    """``delete`` 动作——空载荷。同时接受 `{}` 与缺键。"""

    model_config = _WRITE_CONFIG


class _BulkMoveToSuitePayload(BaseModel):
    """``move_to_suite`` 动作——目标测试集 id（必须同工作区）。"""

    model_config = _WRITE_CONFIG

    target_suite_id: Annotated[str, Field(min_length=1, alias="suiteId")]


class _BulkSetPriorityPayload(BaseModel):
    """``set_priority`` 动作——线上格式使用 :class:`Priority` 枚举。"""

    model_config = _WRITE_CONFIG

    priority: Priority


class _BulkTagsPayload(BaseModel):
    """``add_tags`` / ``remove_tags`` 共用载荷——``tags: list[str]``。"""

    model_config = _WRITE_CONFIG

    tags: list[Annotated[str, Field(min_length=1, max_length=64)]]


class _BulkBatchReplaceDataPayload(BaseModel):
    """``batch_replace_data`` 动作载荷——查找串与替换串。"""

    model_config = _WRITE_CONFIG

    find_text: Annotated[str, Field(min_length=1, alias="findText")]
    replace_with: Annotated[str, Field(alias="replaceWith")]
    target_field: Literal["all", "text", "url"] = Field(default="all", alias="targetField")


class _BulkBatchBindVariablePayload(BaseModel):
    """``batch_bind_variable`` 动作载荷——把占位符绑定到目标字段。"""

    model_config = _WRITE_CONFIG

    target_field: Literal["password", "username", "url", "text"] = Field(alias="targetField")
    variable_key: Annotated[str, Field(min_length=1, alias="variableKey")]


BulkBatchReplaceDataPayload = _BulkBatchReplaceDataPayload
BulkBatchBindVariablePayload = _BulkBatchBindVariablePayload


class BulkDeleteRequest(BaseModel):
    """``action = "delete"`` 变体。"""

    model_config = _WRITE_CONFIG

    action: Literal[BulkAction.DELETE]
    ids: list[str]
    payload: _BulkDeletePayload = Field(default_factory=_BulkDeletePayload)


class BulkMoveToSuiteRequest(BaseModel):
    """``action = "move_to_suite"`` 变体。"""

    model_config = _WRITE_CONFIG

    action: Literal[BulkAction.MOVE_TO_SUITE]
    ids: list[str]
    payload: _BulkMoveToSuitePayload


class BulkSetPriorityRequest(BaseModel):
    """``action = "set_priority"`` 变体。"""

    model_config = _WRITE_CONFIG

    action: Literal[BulkAction.SET_PRIORITY]
    ids: list[str]
    payload: _BulkSetPriorityPayload


class BulkAddTagsRequest(BaseModel):
    """``action = "add_tags"`` 变体。"""

    model_config = _WRITE_CONFIG

    action: Literal[BulkAction.ADD_TAGS]
    ids: list[str]
    payload: _BulkTagsPayload


class BulkRemoveTagsRequest(BaseModel):
    """``action = "remove_tags"`` 变体。"""

    model_config = _WRITE_CONFIG

    action: Literal[BulkAction.REMOVE_TAGS]
    ids: list[str]
    payload: _BulkTagsPayload


class BulkBatchReplaceDataRequest(BaseModel):
    """``action = "batch_replace_data"`` 变体。"""

    model_config = _WRITE_CONFIG

    action: Literal[BulkAction.BATCH_REPLACE_DATA]
    ids: list[str]
    payload: _BulkBatchReplaceDataPayload


class BulkBatchBindVariableRequest(BaseModel):
    """``action = "batch_bind_variable"`` 变体。"""

    model_config = _WRITE_CONFIG

    action: Literal[BulkAction.BATCH_BIND_VARIABLE]
    ids: list[str]
    payload: _BulkBatchBindVariablePayload


def _bulk_discriminator(value: object) -> str | None:
    """返回 ``action`` 字段，使 Pydantic 能挑出正确变体。

        同时接受已解析的模型（model_validate(obj) 期间）与原始 dict
        （JSON 解析期间）。返回 ``None`` 会以 Pydantic
        判别器错误 → 422 的形式浮现。
    """
    if isinstance(value, dict):
        action = value.get("action")
        return str(action) if action is not None else None
    return getattr(value, "action", None)


BulkUpdateRequest = Annotated[
    Annotated[BulkDeleteRequest, Tag(BulkAction.DELETE.value)]
    | Annotated[BulkMoveToSuiteRequest, Tag(BulkAction.MOVE_TO_SUITE.value)]
    | Annotated[BulkSetPriorityRequest, Tag(BulkAction.SET_PRIORITY.value)]
    | Annotated[BulkAddTagsRequest, Tag(BulkAction.ADD_TAGS.value)]
    | Annotated[BulkRemoveTagsRequest, Tag(BulkAction.REMOVE_TAGS.value)]
    | Annotated[BulkBatchReplaceDataRequest, Tag(BulkAction.BATCH_REPLACE_DATA.value)]
    | Annotated[BulkBatchBindVariableRequest, Tag(BulkAction.BATCH_BIND_VARIABLE.value)],
    Discriminator(_bulk_discriminator),
]


class BulkUpdateResponse(BaseModel):
    """``POST /test-cases/bulk-update`` 的 200 响应体（docs/API.md §3.3）。"""

    model_config = ConfigDict(populate_by_name=True)

    updated: int
    audit_ids: list[str] = Field(alias="auditIds", default_factory=list)


class AdHocRunResponse(BaseModel):
    """``POST /test-cases/:id/run`` 的响应形状（docs/API.md §3.3）。

        一个轻量描述符，前端用它深链到刚入队的执行 + 打开
        对应的实时事件房间。``statusUrl`` 相对于 API 根路径，使
        客户端能复用现有的 ``apiClient`` base URL；``wsRoom`` 沿用
        与实时事件网关共享的标准 ``run:<id>`` 频道名。
    """

    __test__ = False  # 不是 pytest 测试类

    model_config = ConfigDict(populate_by_name=True)

    run_id: str = Field(serialization_alias="runId")
    public_id: str = Field(serialization_alias="publicId")
    status_url: str = Field(serialization_alias="statusUrl")
    ws_room: str = Field(serialization_alias="wsRoom")


class TestCaseSearchHit(BaseModel):
    """一条语义/词法搜索结果（M4-2）。"""

    model_config = ConfigDict(populate_by_name=True)

    case_id: str = Field(serialization_alias="caseId")
    name: str
    title: str = ""
    score: float
