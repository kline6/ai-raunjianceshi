"""测试集写入 DTO（docs/API.md §3.4 — M1d-4）。

读取侧的 ``SuitePublic`` 出于历史原因放在 :mod:`divine_api.schemas.project`
（测试集读取路由是最早的使用方）。写入载荷
按 ``docs/API.md §3.4`` 使用 camelCase JSON 别名，而 Python
属性保持 snake_case。``extra="forbid"`` 使 body 中的笔误抛出醒目的
422，而不是被悄悄吞掉（调用方修一处，比半生效的 PATCH 便宜）。
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field
from divine_shared.domain.enums import TestingApproach

from divine_api.schemas.project import WRITE_MODEL_CONFIG


class SuiteCreate(BaseModel):
    """``POST /suites`` 的请求体。

    ``order`` 默认 ``0``；调用方通常留空，交给
    仓储的 ``order ASC, created_at DESC`` 排序来定位该测试集。
    """

    model_config = WRITE_MODEL_CONFIG

    project_id: Annotated[str, Field(min_length=1, alias="projectId")]
    name: Annotated[str, Field(min_length=1, max_length=120)]
    description: str | None = None
    order: int = Field(default=0, ge=0)
    default_testing_approach: TestingApproach | None = Field(
        default=None, alias="defaultTestingApproach"
    )


class SuiteUpdate(BaseModel):
    """``PATCH /suites/:id`` 的请求体（docs/API.md §3.4）。

    所有字段可选；只应用 ``model_dump(exclude_unset=True)`` 中的键。
    ``case_order``（存在时）驱动该测试集内所有活跃用例的原子重排——
    提交的 id 集合必须与实时集合完全一致，否则返回 400 并带
    ``details.missing`` / ``details.unknown``。
    """

    model_config = WRITE_MODEL_CONFIG

    name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    description: str | None = None
    order: int | None = Field(default=None, ge=0)
    default_testing_approach: TestingApproach | None = Field(
        default=None, alias="defaultTestingApproach"
    )
    case_order: list[str] | None = Field(default=None, alias="caseOrder", max_length=1_000)
