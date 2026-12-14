"""DefectService——缺陷读取 + M1d-9 手工写入 API。

缺陷直接携带 ``workspace_id``，因此作用域检查只是单列
比较（无需 测试集 -> 项目 -> 工作区 逐级走）。

写入接口面（M1d-9）：

* ``create(body)``——手工登记；经公开 id 监听器生成 ``SUIT-N``；
  写入 ``created_by="user:<user_id>"``（**绝不** 用 ``"system"``——该
  前缀保留给 M1d-10 的自动登记器）；``agent_diagnosis_kind``
  默认为 :class:`DiagnosisKind.MANUAL_TRIAGE`。
* ``update(defect_id, body)``——强制线性状态流（OPEN →
  IN_PROGRESS → RESOLVED → CLOSED，外加 WONT_FIX 终止）。反向
  迁移需要请求体上 ``force=true``（仅 QA+，但上游角色门禁
  已强制这一点）。进入 RESOLVED 时翻转 ``resolved_at``；
  从 RESOLVED 重开时清除。
* ``sync_external(defect_id)``——仅接口面；M1d-9 抛
  :class:`AdapterNotRegisteredError`，因为尚无适配器注册表
  （真正分派落在 M1d-11..15）。

每次写入都写一条审计行，并返回路由在提交后
发出的 WS 事件，使订阅者绝不会看到一次已回滚写入的幽灵事件。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NamedTuple

from divine_db.audit import write_audit
from divine_db.repositories.defects import DefectCreate as DefectCreateRow
from divine_db.repositories.defects import DefectRepo
from divine_db.repositories.defects import DefectUpdate as DefectUpdateRow
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.suites import SuiteRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_shared.domain.enums import DefectStatus, DiagnosisKind, Severity
from divine_shared.schemas.responses import DefectOut

from divine_api.deps.scope import TenantContext
from divine_api.schemas.defect import DefectCreate, DefectUpdate

if TYPE_CHECKING:
    from divine_db.models.defect import Defect


# ---------------------------------------------------------------------------
# 允许迁移矩阵。
# ---------------------------------------------------------------------------
# == 前向边 ==
# 允许迁移（仅前向边）：
#     OPEN        → IN_PROGRESS, WONT_FIX, CLOSED
#     IN_PROGRESS → RESOLVED, WONT_FIX
#     RESOLVED    → CLOSED
#     CLOSED      → ∅（终态）
#     WONT_FIX    → ∅（终态）
# == 前向边结束 ==
# 反向（重开）边要求 PATCH 请求体上 ``force=true``。上游角色门禁
# 已把端点限制为 QA+，因此这里不再复核。
_ALLOWED_TRANSITIONS: dict[DefectStatus, frozenset[DefectStatus]] = {
    DefectStatus.OPEN: frozenset(
        {DefectStatus.IN_PROGRESS, DefectStatus.WONT_FIX, DefectStatus.CLOSED}
    ),
    DefectStatus.IN_PROGRESS: frozenset(
        {DefectStatus.RESOLVED, DefectStatus.OPEN, DefectStatus.WONT_FIX}
    ),
    DefectStatus.RESOLVED: frozenset({DefectStatus.CLOSED, DefectStatus.OPEN}),
    DefectStatus.CLOSED: frozenset(),
    DefectStatus.WONT_FIX: frozenset({DefectStatus.OPEN}),
}


class InvalidStatusTransitionError(Exception):
    """``PATCH /defects/:id`` 请求体请求了矩阵之外的迁移。

        携带 (``from_status``, ``to_status``) 对，使路由能在 ``details``
        中带上越界边来构建标准 400 信封。
    """

    def __init__(self, *, from_status: DefectStatus, to_status: DefectStatus) -> None:
        super().__init__(f"invalid status transition {from_status.value} -> {to_status.value}")
        self.from_status = from_status
        self.to_status = to_status


class AdapterNotRegisteredError(Exception):
    """在无已注册适配器时调用 ``POST /defects/:id/sync-external``。

        M1d-9 把它暴露为 501 ``ADAPTER_NOT_REGISTERED``，因为真正的
        适配器注册表（Jira / Linear / GitHub）落在 M1d-11..15。
    """

    def __init__(self, *, defect_id: str) -> None:
        super().__init__(f"no external tracker adapter registered for defect {defect_id}")
        self.defect_id = defect_id


class LinkedResourceMissingError(Exception):
    """``test_case_id`` / ``run_id`` / ``requirement_id`` 跨工作区或不存在。"""

    def __init__(self, *, field: str, value: str) -> None:
        super().__init__(f"{field} '{value}' not found in workspace")
        self.field = field
        self.value = value


class DefectWriteResult(NamedTuple):
    """结果包：已持久化的行 + 路由应发出的 WS 事件。"""

    defect: Defect
    ws_event: str
    ws_payload: dict[str, object]


class DefectService:
    def __init__(self, ctx: TenantContext, repo: DefectRepo) -> None:
        self._ctx = ctx
        self._repo = repo

    @property
    def _session(self):  # type: ignore[no-untyped-def]
        return self._repo.session

    # ------------------------------------------------------------------
    # 读取路径
    # ------------------------------------------------------------------

    async def list(
        self,
        *,
        status: DefectStatus | None = None,
        severity: Severity | None = None,
        assignee_id: uuid.UUID | None = None,
        component: str | None = None,
        limit: int = 20,
    ) -> list[DefectOut]:
        rows, _ = await self._repo.list_by_workspace(
            self._ctx.workspace_id,
            status=status,
            severity=severity,
            assignee_id=assignee_id,
            component=component,
            limit=limit,
        )
        return [DefectOut.model_validate(r) for r in rows]

    async def get_by_id(self, defect_id: str) -> DefectOut | None:
        row = await self._repo.get_by_id(defect_id)
        if row is None or row.workspace_id != self._ctx.workspace_id:
            return None
        return DefectOut.model_validate(row)

    # ------------------------------------------------------------------
    # 关联外键的作用域守卫
    # ------------------------------------------------------------------

    async def _test_case_in_scope(self, case_id: str) -> bool:
        case = await TestCaseRepo(self._session).get_by_id(case_id)
        if case is None:
            return False
        suite = await SuiteRepo(self._session).get_by_id(case.suite_id)
        if suite is None:
            return False
        project = await ProjectRepo(self._session).get_by_id(suite.project_id)
        return project is not None and project.workspace_id == self._ctx.workspace_id

    async def _run_in_scope(self, run_id: str) -> bool:
        run = await RunRepo(self._session).get_by_id(run_id)
        if run is None:
            return False
        project = await ProjectRepo(self._session).get_by_id(run.project_id)
        return project is not None and project.workspace_id == self._ctx.workspace_id

    # ------------------------------------------------------------------
    # 写入路径（M1d-9）
    # ------------------------------------------------------------------

    async def create(self, body: DefectCreate) -> DefectWriteResult:
        """手工登记——经公开 id 监听器生成 ``SUIT-N``。"""
        if body.test_case_id is not None and not await self._test_case_in_scope(body.test_case_id):
            raise LinkedResourceMissingError(field="test_case_id", value=body.test_case_id)
        if body.run_id is not None and not await self._run_in_scope(body.run_id):
            raise LinkedResourceMissingError(field="run_id", value=body.run_id)

        created_by = f"user:{self._ctx.user_id}"
        dto = DefectCreateRow(
            workspace_id=self._ctx.workspace_id,
            title=body.title,
            description=body.description,
            severity=body.severity,
            status=DefectStatus.OPEN,
            component=body.component,
            test_case_id=body.test_case_id,
            run_id=body.run_id,
            requirement_id=body.requirement_id,
            created_by=created_by,
            agent_diagnosis_kind=DiagnosisKind.MANUAL_TRIAGE,
        )
        defect = await self._repo.create(dto)

        # 负责人不在 DefectCreate 行 DTO 上（行辅助函数为
        # 自动登记器镜像了历史签名）——在 flush 后设置它，使
        # 公开 id 监听器已经运行过。
        if body.assignee_id is not None:
            defect.assignee_id = body.assignee_id
            await self._session.flush()

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="defect.created",
            resource_type="defect",
            resource_id=defect.id,
            metadata={
                "publicId": defect.public_id,
                "severity": defect.severity.value,
                "manual": True,
            },
        )
        return DefectWriteResult(
            defect=defect,
            ws_event="defect.created",
            ws_payload={
                "defectId": defect.id,
                "publicId": defect.public_id,
                "severity": defect.severity.value,
                "status": defect.status.value,
                "testCaseId": defect.test_case_id,
                "runId": defect.run_id,
                "diagnosisKind": defect.agent_diagnosis_kind.value,
            },
        )

    async def update(self, defect_id: str, body: DefectUpdate) -> DefectWriteResult | None:
        """给缺陷打补丁；强制状态迁移矩阵。

                缺陷跨工作区时返回 ``None``，使路由可以
                转成 404 而不泄露存在性。
        """
        defect = await self._repo.get_by_id(defect_id)
        if defect is None or defect.workspace_id != self._ctx.workspace_id:
            return None

        old_status = defect.status
        old_resolved_at = defect.resolved_at
        new_status: DefectStatus | None = body.status
        if new_status is not None and new_status != old_status:
            self._validate_status_transition(old_status, new_status, force=body.force)

        # 施加允许的变更。
        changed_fields: list[str] = []
        payload = body.model_dump(exclude_unset=True, exclude={"force"})
        for field in ("title", "description", "severity", "component", "assignee_id", "status"):
            if field in payload:
                setattr(defect, field, payload[field])
                changed_fields.append(field)

        # CLOSED 保留解决时间。从 RESOLVED 或 CLOSED 重开都清除旧时间。
        if new_status is not None and new_status != old_status:
            if new_status == DefectStatus.RESOLVED:
                defect.resolved_at = datetime.now(UTC)
            elif new_status != DefectStatus.CLOSED:
                defect.resolved_at = None

        await self._session.flush()

        audit_metadata: dict[str, object] = {
            "publicId": defect.public_id,
            "fields": changed_fields,
        }
        if new_status is not None and new_status != old_status:
            audit_metadata["statusFrom"] = old_status.value
            audit_metadata["statusTo"] = new_status.value
            if body.force:
                audit_metadata["force"] = True
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="defect.updated",
            resource_type="defect",
            resource_id=defect.id,
            metadata=audit_metadata,
        )

        ws_payload: dict[str, object] = {
            "defectId": defect.id,
            "publicId": defect.public_id,
            "fields": changed_fields,
            "status": defect.status.value,
            "severity": defect.severity.value,
        }
        if defect.resolved_at != old_resolved_at:
            ws_payload["resolvedAt"] = (
                defect.resolved_at.isoformat() if defect.resolved_at is not None else None
            )
        return DefectWriteResult(
            defect=defect,
            ws_event="defect.updated",
            ws_payload=ws_payload,
        )

    async def sync_external(self, defect_id: str) -> None:
        """把当前状态强制推送到已配置的跟踪器。

                M1d-9 交付端点接口面，但尚不存在适配器注册表
                （真正分派落在 M1d-11..15）。抛
                :class:`AdapterNotRegisteredError`，使路由发出标准
                501 ``ADAPTER_NOT_REGISTERED`` 信封。作用域检查仍会运行，使
                调用方对跨工作区 id 先拿到 404 再拿到 501。
        """
        defect = await self._repo.get_by_id(defect_id)
        if defect is None or defect.workspace_id != self._ctx.workspace_id:
            return None
        raise AdapterNotRegisteredError(defect_id=defect_id)

    # ------------------------------------------------------------------
    # 辅助函数
    # ------------------------------------------------------------------

    def _validate_status_transition(
        self, old: DefectStatus, new: DefectStatus, *, force: bool
    ) -> None:
        """对非法边抛 :class:`InvalidStatusTransitionError`。

                矩阵允许前向边；其余一切都需要
                ``force=true``。上游角色门禁已把变更限制为
                QA+，因此这里不重复检查角色。
        """
        if new in _ALLOWED_TRANSITIONS[old]:
            return
        if force:
            return
        raise InvalidStatusTransitionError(from_status=old, to_status=new)


__all__ = [
    "_ALLOWED_TRANSITIONS",
    "AdapterNotRegisteredError",
    "DefectService",
    "DefectWriteResult",
    "InvalidStatusTransitionError",
    "LinkedResourceMissingError",
]


# 延迟再导出，以便行 DTO 经本模块被不想走第二条符号路径的
# 调用方导入时，仍能让 mypy 严格模式满意。
_ = (DefectCreateRow, DefectUpdateRow)
