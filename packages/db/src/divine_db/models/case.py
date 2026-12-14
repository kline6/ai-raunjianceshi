"""测试用例 / 步骤 / 标签模型（docs/DATA_MODEL.md §3.4）。

``TestStep.executable`` 有意不是列 —— 它在读时从工作区层级经领域模型
``divine_shared.domain.case.TestStep.executable(tier)`` 计算得出。见 DATA_MODEL §3.4/§5。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from divine_shared.domain.enums import (
    CaseSource,
    CaseStatus,
    Priority,
    TargetKind,
    TestingApproach,
    TestLevel,
)
from divine_shared.text import derive_slug, derive_title

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.types import PortableJSON

if TYPE_CHECKING:
    # 在运行时经 SQLAlchemy 的注册表解析；运行时导入会造成
    # project ↔ case 循环。
    from sqlalchemy.engine.default import DefaultExecutionContext

    from divine_db.models.project import Suite  # noqa: TCH004


def _default_title(context: DefaultExecutionContext) -> str:
    """插入期兜底：从 ``name`` 推导展示标题。

    写入路径（repo/service/ingest）会显式设置 ``title``；这个默认值
    只覆盖直接构造 :class:`TestCase` 的情形（测试、种子数据、历史
    调用点），这样 NOT NULL 契约永远不会被破坏。
    """
    params = context.get_current_parameters()  # type: ignore[no-untyped-call]  # sqlalchemy stub gap
    return derive_title(str(params.get("name") or ""))


def _default_slug(context: DefaultExecutionContext) -> str | None:
    """插入期兜底：当 ``name`` 本身就是技术键时保留它。"""
    params = context.get_current_parameters()  # type: ignore[no-untyped-call]  # sqlalchemy stub gap
    return derive_slug(str(params.get("name") or ""))


class TestCase(Base, TimestampMixin):
    __tablename__ = "test_cases"
    __test__ = False  # 不是 pytest 测试类

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    suite_id: Mapped[str] = mapped_column(
        ForeignKey("suites.id", ondelete="CASCADE"), nullable=False
    )
    # 阻塞项 #3：反规范化的 workspace 指针，于是 ``public_id`` 是每个
    # 工作区唯一（见下方复合约束）而不是全局唯一。每个工作区
    # 自己发 ``TC-N`` 序列（见 :mod:`divine_db.public_id`），所以
    # 全局唯一会让任何第 2 个及以后工作区的第一个用例在 ``TC-1`` 上冲突。
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    public_id: Mapped[str] = mapped_column(String(32), nullable=False)
    # ``name`` 是历史遗留的混合字段（为向后兼容保留，也用作
    # 发布幂等键）。展示用 ``title``；技术查找用
    # ``slug``。见 docs/DATA_MODEL.md §3.4。
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # 人类可读的展示标题 —— 必填，是 UI 唯一渲染成用例
    # 标题的字段。由迁移 0044 从 ``name`` 回填；当发布方
    # 只给出技术名时，写入路径在服务端推导它
    #（divine_shared.text.derive_title）。
    title: Mapped[str] = mapped_column(String(255), nullable=False, default=_default_title)
    # 技术键（生成的测试函数名、自动化键、发布匹配
    # 键）。从未有过的纯手工用例为 NULL。
    slug: Mapped[str | None] = mapped_column(String(255), default=_default_slug)
    description: Mapped[str | None] = mapped_column(Text)
    preconditions: Mapped[str | None] = mapped_column(Text)
    source: Mapped[CaseSource] = mapped_column(
        SAEnum(CaseSource, name="case_source"), nullable=False
    )
    status: Mapped[CaseStatus] = mapped_column(
        SAEnum(CaseStatus, name="case_status"), default=CaseStatus.ACTIVE, nullable=False
    )
    priority: Mapped[Priority] = mapped_column(
        SAEnum(Priority, name="priority"), default=Priority.P2, nullable=False
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    generated_by: Mapped[str | None] = mapped_column(String(64))
    generated_from: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON)
    testing_approach: Mapped[TestingApproach | None] = mapped_column(
        SAEnum(TestingApproach, name="testing_approach")
    )
    test_level: Mapped[TestLevel | None] = mapped_column(SAEnum(TestLevel, name="test_level"))
    framework: Mapped[str | None] = mapped_column(String(64))
    strategy_id: Mapped[str | None] = mapped_column(
        ForeignKey("test_strategies.id", ondelete="SET NULL")
    )
    estimated_ms: Mapped[int | None] = mapped_column(Integer)
    # 阶段 2（生命周期摄入）：把用例关联到它导出的可运行测试文件，
    # 并持久化完整生成源码，这样即使 Web 应用与生命周期主机
    # 不在一处，Web 的 Code 标签页也能用。见 docs DATA_MODEL §3.4。
    automation_file_path: Mapped[str | None] = mapped_column(String(512))
    automation_code: Mapped[str | None] = mapped_column(Text)
    # 阶段 2b（确定性翻译 + 审核门禁）：生成的 ``automation_code`` 的
    # 审核状态。NULL = 还没有自动化；``draft`` = 已翻译/生成但
    # 尚未人工审核；``approved`` = 有人审核并定稿了代码，
    # 确定性执行器可以运行它。执行器必须拒绝运行非 ``approved`` 的自动化。
    # 见 DATA_MODEL §3.4。
    automation_status: Mapped[str | None] = mapped_column(String(16))
    automation_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    automation_reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    # 反规范化的「最近一次运行」指针 —— 由运行摄入服务更新，于是
    # TCM 与用例列表不 join runs 表也能显示状态/耗时。
    last_run_id: Mapped[str | None] = mapped_column(String(32))
    last_run_result: Mapped[str | None] = mapped_column(String(16))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure_reason: Mapped[str | None] = mapped_column(Text)
    last_duration_ms: Mapped[int | None] = mapped_column(Integer)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # M1d：测试集内的人工排序键 —— 支撑拖拽排序 UX（M1d-21/22）。
    # 默认 0；服务层用 created_at ASC 破平。复合
    # `(suite_id, order_in_suite)` 索引声明在下方 `__table_args__` 里；
    # 我们故意不在这里另外发出自动命名的单列索引
    #（plan-05b 明确排除 ix_test_cases_order_in_suite）。
    order_in_suite: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # M12-3：截图 diff 查看器的按用例像素差异阈值覆盖
    #（docs/ROADMAP.md M12-3）。NULL = 使用查看器的客户端
    # 默认值（screenshot-diff.ts 里的 `DEFAULT_PIXEL_THRESHOLD`）。0-255 范围
    # 在 API 层强制（schemas/test_case.py 的 `TestCaseUpdate`）。
    diff_threshold: Mapped[int | None] = mapped_column(Integer)
    # 数据驱动测试（DDT）：为测试用例定义的参数键
    dataset_schema: Mapped[list[str] | None] = mapped_column(PortableJSON)
    # 数据驱动测试（DDT）：场景/角色参数行列表
    dataset_rows: Mapped[list[dict[str, Any]] | None] = mapped_column(PortableJSON)

    suite: Mapped[Suite] = relationship("Suite")
    steps: Mapped[list[TestStep]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="TestStep.order"
    )
    tags: Mapped[list[CaseTag]] = relationship(cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("workspace_id", "public_id", name="uq_test_cases_workspace_public_id"),
        Index("ix_test_cases_suite_status", "suite_id", "status"),
        Index("ix_test_cases_source", "source"),
        Index("ix_test_cases_deleted_at", "deleted_at"),
        Index("ix_test_cases_suite_order", "suite_id", "order_in_suite"),
        Index("ix_test_cases_suite_slug", "suite_id", "slug"),
        Index("ix_test_cases_testing_approach", "testing_approach"),
        Index("ix_test_cases_strategy_id", "strategy_id"),
    )


class TestStep(Base):
    __tablename__ = "test_steps"
    __test__ = False  # 不是 pytest 测试类

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(
        ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False
    )
    order: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    expected: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON)

    # 新增 —— 按步骤的 MCP 路由
    mcp_provider: Mapped[str] = mapped_column(String(64), default="playwright-mcp", nullable=False)
    target_kind: Mapped[TargetKind] = mapped_column(
        SAEnum(TargetKind, name="target_kind"), default=TargetKind.FE_WEB, nullable=False
    )

    case: Mapped[TestCase] = relationship(back_populates="steps")

    __table_args__ = (
        UniqueConstraint("case_id", "order", name="uq_test_steps_case_order"),
        Index("ix_test_steps_mcp_provider", "mcp_provider"),
        Index("ix_test_steps_target_kind", "target_kind"),
    )

    # 注意：`executable` 有意不是列 —— 它取决于读时的
    # 工作区层级。见领域模型 `TestStep.executable(tier)`。


class CaseTag(Base):
    __tablename__ = "case_tags"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    case_id: Mapped[str] = mapped_column(
        ForeignKey("test_cases.id", ondelete="CASCADE"), nullable=False
    )
    tag: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("case_id", "tag", name="uq_case_tags_case_tag"),
        Index("ix_case_tags_tag", "tag"),
    )
