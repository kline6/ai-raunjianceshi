"""项目 + 测试集响应/写入 DTO（docs/API.md §3.2、§3.4）。

写入接口面（M1d-5）覆盖 ``POST /projects``、``PATCH /projects/:id``、
``DELETE /projects/:id?confirmCascade=...`` 与 ``POST /projects/:id/restore``。
按 ``docs/API.md §3.2``，所有写入载荷使用 camelCase JSON 别名，
而 Python 属性保持 snake_case。``extra="forbid"`` 使 body 中的笔误
抛出醒目的 422，而不是被悄悄吞掉。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field
from divine_shared.domain.enums import TestingApproach
from divine_shared.schemas.responses import ProjectOut

WRITE_MODEL_CONFIG = ConfigDict(
    populate_by_name=True,
    str_strip_whitespace=True,
    extra="forbid",
)


class ProjectPublic(ProjectOut):
    """一个项目，按工作区限定作用域（docs/API.md §3.2）。"""


class SuitePublic(BaseModel):
    """一个测试集及其未删除的 ``case_count``（由服务层设置）。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    name: str
    description: str | None = None
    order: int
    case_count: int
    default_testing_approach: TestingApproach | None = None
    created_at: datetime
    updated_at: datetime


class ProjectCreate(BaseModel):
    """``POST /projects`` 的请求体（docs/API.md §3.2）。

    ``slug`` 可选——缺省时服务层经
    :func:`divine_api.utils.slug.slugify` 从 ``name`` 推导，冲突时
    追加一次 ``-2`` 后缀重试，仍冲突才冒泡 409。
    """

    model_config = WRITE_MODEL_CONFIG

    name: Annotated[str, Field(min_length=1, max_length=120)]
    slug: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    description: str | None = None


class ProjectUpdate(BaseModel):
    """``PATCH /projects/:id`` 的请求体（docs/API.md §3.2）。

    创建后 Slug **不可变**——尝试 PATCH 它会抛 400
    ``IMMUTABLE_SLUG``。``gating_suite_id`` 必须引用活在本项目内的测试集
    （跨项目赋值抛 400 ``INVALID_GATING_SUITE``）。所有字段可选；
    只应用 ``model_dump(exclude_unset=True)`` 中的键。
    """

    model_config = WRITE_MODEL_CONFIG

    name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    description: str | None = None
    gating_suite_id: str | None = Field(default=None, alias="gatingSuiteId")
    default_mcp_routing: dict[str, Any] | None = Field(default=None, alias="defaultMcpRouting")
    # 路由通过下面的校验器显式拒绝 ``slug``，使 400 信封
    # 报出 ``IMMUTABLE_SLUG``，而不是 Pydantic 通用的
    # ``extra_forbidden``。保留该字段（用哨兵值）让
    # 服务层能识别这次尝试并抛出有类型的错误。
    slug: str | None = Field(default=None)
