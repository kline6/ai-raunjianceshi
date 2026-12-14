"""测试用例 / 步骤的领域模型（docs/DATA_MODEL.md §2.2）。

``TestStep.executable`` 是 **计算型** 领域方法 —— 它取决于读取时
工作区的 LLM 就绪状态，因此有意 **不** 做成数据库列（见
DATA_MODEL.md §3.4 / §5）。
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from pydantic import Field

from divine_shared.domain.base import DomainModel
from divine_shared.domain.enums import (
    CaseSource,
    CaseStatus,
    Priority,
    TargetKind,
)


class TestStep(DomainModel):
    __test__ = False  # 不是 pytest 测试类

    id: str
    case_id: str
    order: int
    action: str
    expected: str
    code: str | None = None
    data: dict[str, Any] | None = None
    mcp_provider: str = "playwright-mcp"
    target_kind: TargetKind = TargetKind.FE_WEB

    def executable(self, llm_ready: bool) -> bool:
        """带代码的步骤可运行；只有动作的步骤需要已校验的 LLM。"""
        if self.code:
            return True
        return llm_ready and bool(self.action)


class TestCase(DomainModel):
    __test__ = False  # 不是 pytest 测试类

    id: str
    suite_id: str
    public_id: str
    name: str
    description: str | None = None
    preconditions: str | None = None
    source: CaseSource
    status: CaseStatus = CaseStatus.ACTIVE
    priority: Priority = Priority.P2
    owner_id: uuid.UUID | None = None
    generated_by: str | None = None
    generated_from: dict[str, Any] | None = None
    estimated_ms: int | None = None
    created_at: dt.datetime
    updated_at: dt.datetime
    deleted_at: dt.datetime | None = None
    steps: list[TestStep] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
