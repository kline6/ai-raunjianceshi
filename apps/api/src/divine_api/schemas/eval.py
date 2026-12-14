"""评估框架 API schema（M4-8）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class EvalRunRequest(BaseModel):
    """``POST /eval/runs`` 的请求体。"""

    model_config = ConfigDict(extra="forbid")

    suite_name: str = Field(default="default", max_length=120)


class EvalFixtureResult(BaseModel):
    """报告中按夹具的通过/失败行。"""

    suite: str
    fixture: str
    passed: bool
    detail: str


class EvalRunPublic(BaseModel):
    """``GET /eval/runs/:id`` 与 ``POST /eval/runs`` 的响应。"""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    suite_name: str = Field(serialization_alias="suiteName")
    fixtures_count: int = Field(serialization_alias="fixturesCount")
    passed: int
    failed: int
    model_id: str = Field(serialization_alias="modelId")
    run_at: datetime = Field(serialization_alias="runAt")
    results: list[EvalFixtureResult] = Field(default_factory=list)


class EvalRunListItem(BaseModel):
    """评分回归看板上的一行（M5-2）。"""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    suite_name: str = Field(serialization_alias="suiteName")
    fixtures_count: int = Field(serialization_alias="fixturesCount")
    passed: int
    failed: int
    score_pct: float = Field(serialization_alias="scorePct")
    model_id: str = Field(serialization_alias="modelId")
    run_at: datetime = Field(serialization_alias="runAt")


class EvalRunListEnvelope(BaseModel):
    """``GET /eval/runs``——按时间倒序的评估执行历史。"""

    items: list[EvalRunListItem] = Field(default_factory=list)


class EvalSuiteInfo(BaseModel):
    """一个金标准数据集及其夹具数量（M5-2）。"""

    model_config = ConfigDict(populate_by_name=True)

    suite: str
    fixtures: int


class EvalFixturesEnvelope(BaseModel):
    """``GET /eval/fixtures``——CI 执行所打分的内置金标准数据集。"""

    items: list[EvalSuiteInfo] = Field(default_factory=list)
