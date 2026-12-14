"""分析响应 DTO（docs/API.md §3.8）。

字段别名使用 API.md 中的 camelCase 线上名（``passRate``、``runCount``
……）。``model_config`` 启用 ``populate_by_name``，因此服务层用
snake_case 关键字参数构建，而 JSON 序列化为 camelCase（在路由处 ``by_alias``）。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class KpisOut(BaseModel):
    """``GET /analytics/kpis`` → 通过率、执行次数、平均时长、未关闭缺陷。"""

    model_config = ConfigDict(populate_by_name=True)

    pass_rate: float = Field(alias="passRate")
    run_count: int = Field(alias="runCount")
    avg_duration_ms: float = Field(alias="avgDurationMs")
    defects_open: int = Field(alias="defectsOpen")


class PassRatePoint(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    date: str
    pass_rate: float = Field(alias="passRate")


class PassRateSeriesOut(BaseModel):
    """``GET /analytics/pass-rate`` → 升序时间序列 + 样本总量。"""

    series: list[PassRatePoint] = Field(default_factory=list)
    total: int


class CoverageSuiteRow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    suite_id: str = Field(alias="suiteId")
    name: str
    total: int
    covered: int
    coverage: float


class CoverageRequirementRow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    requirement_id: str = Field(alias="requirementId")
    total: int
    covered: int


class CoverageOut(BaseModel):
    """``GET /analytics/coverage`` → 按测试集与按需求的覆盖率。"""

    model_config = ConfigDict(populate_by_name=True)

    by_suite: list[CoverageSuiteRow] = Field(default_factory=list, alias="bySuite")
    by_requirement: list[CoverageRequirementRow] = Field(
        default_factory=list, alias="byRequirement"
    )


class FlakyCaseOut(BaseModel):
    __test__ = False  # 不是 pytest 测试类

    model_config = ConfigDict(populate_by_name=True)

    case_id: str = Field(alias="caseId")
    public_id: str = Field(alias="publicId")
    flake_rate: float = Field(alias="flakeRate")
    sample_size: int = Field(alias="sampleSize")


class HeatmapCell(BaseModel):
    """日 x 小时网格中的一个执行数单元。"""

    day: datetime
    hour: int
    count: int


class ReadinessBlocker(BaseModel):
    type: str
    message: str
    ref: str | None = None


class ReadinessOut(BaseModel):
    """``GET /analytics/readiness`` → 确定性的发布就绪评分。"""

    score: int
    gate_status: str = "NOT_CONFIGURED"
    blockers: list[ReadinessBlocker] = Field(default_factory=list)
