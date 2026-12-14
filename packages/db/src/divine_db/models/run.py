"""Run / RunStep / Artifact 模型（docs/DATA_MODEL.md §3.6）。

``metadata`` 在 ``DeclarativeBase`` 上是保留字（它会遮蔽 ``Base.metadata``），
所以 Python 属性名取 ``metadata_json``，DB 列仍叫
``metadata``（见 DATA_MODEL §3.1 命名说明）。

"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Enum as SAEnum
from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from divine_shared.domain.enums import ArtifactKind, RunStatus, RunTrigger, StepOutcome

from divine_db.base import Base, TimestampMixin
from divine_db.ids import new_id
from divine_db.types import PortableJSON, UtcDateTime


class Run(Base, TimestampMixin):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    public_id: Mapped[str] = mapped_column(String(32), nullable=False)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    # 阻塞项 #3：按工作区的 ``public_id``（R-N 按工作区发放），于是
    # 全局唯一会跨工作区冲突。从项目反规范化；由 ``before_insert``
    # 监听器填充（divine_db.public_id）。
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    branch: Mapped[str | None] = mapped_column(String(120))
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    env: Mapped[str] = mapped_column(String(32), default="staging", nullable=False)
    trigger: Mapped[RunTrigger] = mapped_column(
        SAEnum(RunTrigger, name="run_trigger"), nullable=False
    )
    triggered_by: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[RunStatus] = mapped_column(
        SAEnum(RunStatus, name="run_status"), default=RunStatus.QUEUED, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    duration_ms: Mapped[int | None] = mapped_column(Integer)

    total_steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    passed_steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column("metadata", PortableJSON)

    __table_args__ = (
        UniqueConstraint("workspace_id", "public_id", name="uq_runs_workspace_public_id"),
        Index("ix_runs_project_status", "project_id", "status"),
        Index("ix_runs_created_at", "created_at"),
    )


class RunStep(Base, TimestampMixin):
    __tablename__ = "run_steps"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    # case_id 上不加 CASCADE —— 用例删除后保留历史执行数据。
    case_id: Mapped[str] = mapped_column(ForeignKey("test_cases.id"), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[StepOutcome] = mapped_column(
        SAEnum(StepOutcome, name="step_outcome"), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    stdout: Mapped[str | None] = mapped_column(Text)
    stderr: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    error_stack: Mapped[str | None] = mapped_column(Text)
    # M5-1：本步骤捕获的规范化 MCP 输出 —— 时间旅行回放的 diff 查看器
    # 据此按步骤计算增量。
    state_snapshot: Mapped[dict[str, Any] | None] = mapped_column(PortableJSON)

    __table_args__ = (Index("ix_run_steps_run_outcome", "run_id", "outcome"),)


class Artifact(Base, TimestampMixin):
    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_step_id: Mapped[str] = mapped_column(
        ForeignKey("run_steps.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[ArtifactKind] = mapped_column(
        SAEnum(ArtifactKind, name="artifact_kind"), nullable=False
    )
    url: Mapped[str] = mapped_column(String(1024), nullable=False)  # 存储位置：s3:// 或 file://
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column("metadata", PortableJSON)

    __table_args__ = (Index("ix_artifacts_run_step_id", "run_step_id"),)
