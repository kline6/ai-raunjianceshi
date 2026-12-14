"""SuiteService——套件域的读取 + M1d-4 写入 API。

读取路径：套件经其父项目的 workspace 作用域（套件
没有 ``workspace_id`` 列）。跨工作区 id 时方法返回 ``None``，
使路由映射为 404，而不向非属主泄露存在性。

写入路径（M1d-4）：``create``、``update``（含原子 ``case_order``
重排）、``soft_delete_with_cascade``、``restore``。每个方法开启由
调用方拥有的单个事务（路由提交）、调用 repo、写
审计，并填好 WS 事件辅助，供路由在提交后触发，使
订阅者绝不会看到一次已回滚写入的幽灵事件。
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, NamedTuple

from divine_db.audit import write_audit
from divine_db.models.project import Suite
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.suites import SuiteRepo
from divine_shared.schemas.responses import SuiteOut

from divine_api.deps.scope import TenantContext
from divine_api.services.project_scope import project_belongs_to_workspace

if TYPE_CHECKING:
    from divine_api.schemas.suite import SuiteCreate, SuiteUpdate


class CaseOrderMismatchError(Exception):
    """``case_order`` 与套件的活跃用例集合不匹配时抛出。

        按 docs/API.md §326，路由把它转成 400，带 ``details.missing`` /
        ``details.unknown`` / ``details.duplicate``。
    """

    def __init__(
        self,
        *,
        missing: list[str],
        unknown: list[str],
        duplicates: list[str],
    ) -> None:
        super().__init__("case_order must contain every active case id exactly once")
        self.missing = missing
        self.unknown = unknown
        self.duplicates = duplicates


class ConfirmCascadeRequiredError(Exception):
    """DELETE 缺少 ``confirmCascade=true`` 且套件有用例时抛出。

        按 M1d 错误矩阵（plan-05b 附录 H），路由把它转成 409
        ``CONFIRM_CASCADE_REQUIRED``，带 ``details.childCount``
        与 ``details.resourceType="suite"``。
    """

    def __init__(self, *, child_count: int) -> None:
        super().__init__("delete requires confirmCascade=true — suite has child cases")
        self.child_count = child_count


class SuiteWriteResult(NamedTuple):
    """结果包：读取 DTO + 路由应发出的 WS 事件。

        把 WS 事件留在带外（而不是让服务直接发布）
        使路由可以等事务提交后再广播——订阅者绝不会
        观察到一次已回滚写入的幽灵事件。
    """

    suite: SuiteOut
    ws_event: str
    ws_payload: dict[str, object]


class SuiteService:
    def __init__(self, ctx: TenantContext, repo: SuiteRepo, project_repo: ProjectRepo) -> None:
        self._ctx, self._repo = ctx, repo
        self._project_repo, self._session = project_repo, repo.session

    async def _project_in_scope(self, project_id: str) -> bool:
        return await project_belongs_to_workspace(
            self._project_repo, project_id, self._ctx.workspace_id
        )

    async def _load_active_suite_in_scope(self, suite_id: str) -> Suite | None:
        """返回属于活跃工作区的活跃（未删除）套件。"""
        suite = await self._repo.get_active_by_id(suite_id)
        if suite is None or not await self._project_in_scope(suite.project_id):
            return None
        return suite

    # ------------------------------------------------------------------
    # 读取路径（M1a）
    # ------------------------------------------------------------------

    async def list(self, project_id: str) -> list[SuiteOut] | None:
        if not await self._project_in_scope(project_id):
            return None
        rows = await self._repo.list_by_project(project_id)
        return [SuiteOut.model_validate(r) for r in rows]

    async def get_by_id(self, suite_id: str) -> SuiteOut | None:
        row = await self._repo.get_by_id(suite_id)
        if row is None or not await self._project_in_scope(row.project_id):
            return None
        return SuiteOut.model_validate(row)

    # ------------------------------------------------------------------
    # 写入路径（M1d-4）
    # ------------------------------------------------------------------

    async def create(self, body: SuiteCreate) -> SuiteWriteResult | None:
        """在指定项目下创建套件。

                目标项目跨工作区时返回 ``None``——路由
                映射为 404（**绝不**是 403，以避免枚举预言机）。
        """
        if not await self._project_in_scope(body.project_id):
            return None

        suite = Suite(
            project_id=body.project_id,
            name=body.name,
            description=body.description,
            order=body.order,
            default_testing_approach=body.default_testing_approach,
        )
        self._session.add(suite)
        await self._session.flush()

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="suite.created",
            resource_type="suite",
            resource_id=suite.id,
            metadata={
                "projectId": suite.project_id,
                "name": suite.name,
            },
        )
        return SuiteWriteResult(
            suite=SuiteOut.model_validate(suite),
            ws_event="suite.created",
            ws_payload={
                "suiteId": suite.id,
                "projectId": suite.project_id,
                "name": suite.name,
            },
        )

    async def update(self, suite_id: str, body: SuiteUpdate) -> SuiteWriteResult | None:
        """打元数据补丁；可选在同一事务内原子重排 ``case_order``。

                ``case_order`` 必须恰好包含套件中每个活跃用例 id 各一次
                ——不匹配会抛 :class:`CaseOrderMismatchError`，路由把它
                映射为 400，带 ``details.missing`` / ``details.unknown`` /
                ``details.duplicate``。

                提供 ``case_order`` 时审计发 ``suite.case_order.reordered``，
                任何元数据列变动时发 ``suite.updated``。路由
                拿到一个 WS 事件——发生重排时为 ``suite.case_order.reordered``，
                否则为 ``suite.updated``。
        """
        suite = await self._load_active_suite_in_scope(suite_id)
        if suite is None:
            return None

        payload = body.model_dump(exclude_unset=True)
        changed_fields: list[str] = []
        for field in ("name", "description", "order", "default_testing_approach"):
            if field in payload:
                setattr(suite, field, payload[field])
                changed_fields.append(field)

        reorder_emitted = False
        cascade_case_ids: list[str] = []
        if "case_order" in payload and payload["case_order"] is not None:
            submitted = list(payload["case_order"])
            live = await self._repo.active_case_ids_in_order(suite.id)
            live_set = set(live)
            submitted_set = set(submitted)
            duplicates = sorted(cid for cid, count in Counter(submitted).items() if count > 1)
            missing = sorted(live_set - submitted_set)
            unknown = sorted(submitted_set - live_set)
            if duplicates or missing or unknown:
                raise CaseOrderMismatchError(
                    missing=missing, unknown=unknown, duplicates=duplicates
                )
            await self._repo.reorder_active_cases(suite.id, submitted)
            cascade_case_ids = submitted
            reorder_emitted = True
            # 元数据未变时把 ``order`` 赋给自身，使该行的
            # ``updated_at`` 通过 TimestampMixin 的 onupdate
            # 钩子推进（对 test_cases 的批量 UPDATE 不会推进父行）。
            if not changed_fields:
                suite.order = suite.order
            changed_fields.append("case_order")

        await self._session.flush()

        if reorder_emitted:
            await write_audit(
                self._session,
                workspace_id=self._ctx.workspace_id,
                user_id=self._ctx.user_id,
                action="suite.case_order.reordered",
                resource_type="suite",
                resource_id=suite.id,
                metadata={"caseIds": cascade_case_ids},
            )
        if any(f for f in changed_fields if f != "case_order"):
            await write_audit(
                self._session,
                workspace_id=self._ctx.workspace_id,
                user_id=self._ctx.user_id,
                action="suite.updated",
                resource_type="suite",
                resource_id=suite.id,
                metadata={"fields": [f for f in changed_fields if f != "case_order"]},
            )

        if reorder_emitted:
            ws_event = "suite.case_order.reordered"
            ws_payload: dict[str, object] = {
                "suiteId": suite.id,
                "caseIds": cascade_case_ids,
            }
        else:
            ws_event = "suite.updated"
            ws_payload = {
                "suiteId": suite.id,
                "fields": changed_fields,
            }
        return SuiteWriteResult(
            suite=SuiteOut.model_validate(suite),
            ws_event=ws_event,
            ws_payload=ws_payload,
        )

    async def soft_delete_with_cascade(
        self, suite_id: str, *, confirm_cascade: bool
    ) -> SuiteWriteResult | None:
        """软删除套件（确认后级联子用例）。

                级联预检针对活跃子行的实时计数运行；
                若 ``confirm_cascade`` 为 False 且计数 > 0，
                则抛 :class:`ConfirmCascadeRequiredError`，带上 ``child_count``，供
                路由构造规范信封。零活跃用例的套件立即软删除
                （无需确认——没有东西要级联）。
        """
        suite = await self._load_active_suite_in_scope(suite_id)
        if suite is None:
            return None

        child_count = await self._repo.count_active_children(suite.id)
        if child_count > 0 and not confirm_cascade:
            raise ConfirmCascadeRequiredError(child_count=child_count)

        suite_touched, cascaded = await self._repo.soft_delete_with_cascade(suite.id)
        if not suite_touched:
            # 竞态：在活跃套件加载与批量 UPDATE 之间，另一个写入者
            # 把它墓碑化了。按未找到处理，使路由发出
            # 404（幂等）。
            return None

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="suite.soft_deleted_with_cascade",
            resource_type="suite",
            resource_id=suite.id,
            metadata={
                "childCaseIds": cascaded,
                "childCount": len(cascaded),
            },
        )
        # repo 的批量 UPDATE 已使内存中套件行的 ``deleted_at`` / ``updated_at``
        # 属性过期；刷新一下，让 SuiteOut 看到变更后的列，
        # 而不是触发一次隐式懒加载
        # （在 asyncpg 下会抛 ``MissingGreenlet``）。
        await self._session.refresh(suite)
        return SuiteWriteResult(
            suite=SuiteOut.model_validate(suite),
            ws_event="suite.deleted",
            ws_payload={
                "suiteId": suite.id,
                "cascadedCaseIds": cascaded,
            },
        )

    async def restore(self, suite_id: str) -> SuiteWriteResult | None:
        """清除套件上的 ``deleted_at``（子行保持墓碑状态）。

                套件不存在或位于其他工作区时返回 ``None``
                （路由映射为 404）。套件被恢复或本就活跃时返回
                结果（幂等——成功恢复后重复 POST 在线上返回同一个
                204 信封）。
        """
        # 加载时**不**带 deleted_at 过滤——恢复需要翻转一条
        # 墓碑行，而不是活跃行。跨工作区 404 仍然优先。
        suite = await self._repo.get_by_id(suite_id)
        if suite is None or not await self._project_in_scope(suite.project_id):
            return None

        was_deleted = suite.deleted_at is not None
        if was_deleted:
            # 幂等性：若在加载与翻转之间竞态清除了墓碑，
            # ``restore`` 直接空转（返回 False）；我们仍发
            # 审计行，使运维能看到这次意图。
            await self._repo.restore(suite.id)
            await write_audit(
                self._session,
                workspace_id=self._ctx.workspace_id,
                user_id=self._ctx.user_id,
                action="suite.restored",
                resource_type="suite",
                resource_id=suite.id,
                metadata={"projectId": suite.project_id},
            )
        # 刷新一下，让 SuiteOut 反映已清除的 deleted_at（若有）。
        await self._session.refresh(suite)
        return SuiteWriteResult(
            suite=SuiteOut.model_validate(suite),
            ws_event="suite.restored",
            ws_payload={
                "suiteId": suite.id,
                "projectId": suite.project_id,
            },
        )
