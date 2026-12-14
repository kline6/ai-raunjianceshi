"""RequirementWriteService——M1d-6 需求 + 关联的 CRUD。

实现 plan-05b § M1d-6 声明的变更接口面：

* ``POST /requirements``——创建需求，公开 id ``REQ-N`` 由
  ``before_insert`` 监听器（由 ``set_workspace_id`` 驱动）分配。
* ``PATCH /requirements/:id``——元数据补丁（标题 / 描述 / 来源 /
  external_url）。
* ``DELETE /requirements/:id``——软删除（``deleted_at`` 墓碑），重复删除
  幂等并返回 404（该行已不可见）。
* ``POST /requirements/:id/restore``——清除墓碑；对已活跃行幂等
  （返回 204 且不推进 ``updated_at``）。
* ``POST /requirements/:id/links``——把需求关联到测试用例。两者
  必须位于同一工作区；否则服务抛
  :class:`CrossWorkspaceLinkError`，路由映射为 400
  ``CROSS_WORKSPACE_LINK`` 信封。
* ``DELETE /requirements/:id/links/:case_id``——移除关联；join 行
  已不存在时 404。

所有写入路径都经 :func:`write_audit` 写显式审计行，外加一个类型化
WS 事件辅助。事务提交由路由负责，使订阅者无法
观察到一次已回滚写入的幽灵事件。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from divine_db.audit import write_audit
from divine_db.public_id import set_workspace_id
from divine_db.repositories.requirements import (
    RequirementRepo,
)
from divine_db.repositories.requirements import (
    RequirementUpdate as RepoRequirementUpdate,
)
from divine_db.repositories.test_cases import TestCaseRepo

from divine_api.deps.scope import TenantContext
from divine_api.services.project_scope import project_belongs_to_workspace

if TYPE_CHECKING:
    from divine_db.models.requirement import Requirement, RequirementLink
    from divine_db.repositories.projects import ProjectRepo

    from divine_api.schemas.requirement import (
        RequirementCreate as SchemaRequirementCreate,
    )
    from divine_api.schemas.requirement import (
        RequirementUpdate as SchemaRequirementUpdate,
    )


class CrossWorkspaceLinkError(Exception):
    """``POST /requirements/:id/links`` 跨两个工作区时抛出。

        路由转成 ``400 CROSS_WORKSPACE_LINK``，并把两个工作区 id 放进
        ``details``（docs/API.md §1 错误表）。用 400（而非 403）是因为
        目标用例的存在性可经公开 id 命名空间观察到。
    """

    def __init__(self, *, requirement_id: str, case_id: str, req_ws: str, case_ws: str) -> None:
        super().__init__("requirement and case belong to different workspaces")
        self.requirement_id = requirement_id
        self.case_id = case_id
        self.requirement_workspace_id = req_ws
        self.case_workspace_id = case_ws


class RequirementWriteResult(NamedTuple):
    """结果包：已持久化的行 + 路由发出的 WS 事件。

        把 WS 事件留在带外（而不是让服务直接发布）
        使路由可以等提交后再广播——订阅者绝不会
        观察到一次已回滚事务的幽灵事件。
    """

    requirement: Requirement
    ws_event: str
    ws_payload: dict[str, object]


class RequirementLinkResult(NamedTuple):
    """关联创建的结果包。"""

    link: RequirementLink
    ws_event: str
    ws_payload: dict[str, object]


class RequirementWriteService:
    """全部 M1d-6 写入逻辑。读取路径仍留在既有读取路由上。"""

    def __init__(
        self,
        ctx: TenantContext,
        repo: RequirementRepo,
        project_repo: ProjectRepo,
        case_repo: TestCaseRepo,
    ) -> None:
        self._ctx, self._repo, self._session = ctx, repo, repo.session
        self._project_repo = project_repo
        self._case_repo = case_repo

    # ------------------------------------------------------------------
    # 作用域守卫
    # ------------------------------------------------------------------

    async def _project_in_scope(self, project_id: str) -> bool:
        return await project_belongs_to_workspace(
            self._project_repo, project_id, self._ctx.workspace_id
        )

    async def _load_in_scope(self, req_id: str) -> Requirement | None:
        """仅当需求所属项目在当前工作区时才载入该需求。

                ``None`` 同时覆盖跨工作区 404 情形与软删除行情形
                ——路由故意无法区分它们（对已删除 id
                不构成枚举预言机）。
        """
        row = await self._repo.get_by_id(req_id)
        if row is None or not await self._project_in_scope(row.project_id):
            return None
        if row.deleted_at is not None:
            return None
        return row

    # ------------------------------------------------------------------
    # 写入路径
    # ------------------------------------------------------------------

    async def create(self, body: SchemaRequirementCreate) -> RequirementWriteResult | None:
        """创建需求 + 经监听器分配 ``REQ-N`` 公开 id。"""
        if not await self._project_in_scope(body.project_id):
            return None

        from divine_db.models.requirement import Requirement as ReqModel

        row = ReqModel(
            project_id=body.project_id,
            title=body.title,
            description=body.description,
            source=body.source,
            external_url=body.external_url,
        )
        set_workspace_id(row, self._ctx.workspace_id)
        self._session.add(row)
        await self._session.flush()

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="requirement.created",
            resource_type="requirement",
            resource_id=row.id,
            metadata={"publicId": row.public_id, "projectId": row.project_id},
        )
        return RequirementWriteResult(
            requirement=row,
            ws_event="requirement.created",
            ws_payload={
                "requirementId": row.id,
                "publicId": row.public_id,
                "projectId": row.project_id,
                "by": self._ctx.user_id,
            },
        )

    async def update(
        self, req_id: str, body: SchemaRequirementUpdate
    ) -> RequirementWriteResult | None:
        """打元数据补丁；只应用 ``model_dump(exclude_unset=True)`` 中的键。"""
        if await self._load_in_scope(req_id) is None:
            return None

        repo_dto = RepoRequirementUpdate(**body.model_dump(exclude_unset=True))
        updated = await self._repo.update_metadata(req_id, repo_dto)
        if updated is None:
            return None
        changed_fields = sorted(body.model_dump(exclude_unset=True).keys())

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="requirement.updated",
            resource_type="requirement",
            resource_id=updated.id,
            metadata={"publicId": updated.public_id, "fields": changed_fields},
        )
        return RequirementWriteResult(
            requirement=updated,
            ws_event="requirement.updated",
            ws_payload={
                "requirementId": updated.id,
                "publicId": updated.public_id,
                "fields": changed_fields,
            },
        )

    async def soft_delete(self, req_id: str) -> RequirementWriteResult | None:
        """设置 ``deleted_at``；重复删除幂等并返回 ``None``（路由 → 404）。"""
        row = await self._load_in_scope(req_id)
        if row is None:
            return None
        ok = await self._repo.mark_deleted(req_id)
        if not ok:
            return None

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="requirement.soft_deleted",
            resource_type="requirement",
            resource_id=row.id,
            metadata={"publicId": row.public_id},
        )
        return RequirementWriteResult(
            requirement=row,
            ws_event="requirement.deleted",
            ws_payload={"requirementId": row.id, "publicId": row.public_id},
        )

    async def restore(self, req_id: str) -> RequirementWriteResult | None:
        """清除 ``deleted_at``；对已活跃行幂等。

                成功时返回该需求；行从未存在或属于其他工作区时返回 ``None``
                （两种情况下路由都 → 404）。
        """
        # 绕过会隐藏软删除行的 ``_load_in_scope``；我们需要
        # 找到墓碑行来恢复它。重新检查工作区作用域。
        row = await self._repo.get_by_id(req_id)
        if row is None or not await self._project_in_scope(row.project_id):
            return None
        was_deleted = row.deleted_at is not None
        await self._repo.clear_deleted(req_id)

        if was_deleted:
            await write_audit(
                self._session,
                workspace_id=self._ctx.workspace_id,
                user_id=self._ctx.user_id,
                action="requirement.restored",
                resource_type="requirement",
                resource_id=row.id,
                metadata={"publicId": row.public_id},
            )
        return RequirementWriteResult(
            requirement=row,
            ws_event="requirement.restored",
            ws_payload={"requirementId": row.id, "publicId": row.public_id},
        )

    # ------------------------------------------------------------------
    # 关联路径
    # ------------------------------------------------------------------

    async def create_link(self, req_id: str, case_id: str) -> RequirementLinkResult | None:
        """经同工作区守卫后把需求关联到用例。

                需求对该工作区不可见（跨工作区或已软删除）时返回 ``None``
                ——路由映射为 404。需求在本工作区而用例不在时抛
                :class:`CrossWorkspaceLinkError`——路由映射为 400。
                关联已存在时返回现有链接（空转）。
        """
        req = await self._load_in_scope(req_id)
        if req is None:
            return None

        # 解析两侧的工作区 id。需求始终位于
        # 当前工作区（见上方守卫）；用例则未必。
        case = await self._case_repo.get_by_id(case_id)
        if case is None:
            return None
        from divine_db.repositories.suites import SuiteRepo

        suite_repo = SuiteRepo(self._session)
        suite = await suite_repo.get_by_id(case.suite_id)
        case_project = (
            await self._project_repo.get_by_id(suite.project_id) if suite is not None else None
        )
        case_workspace_id = case_project.workspace_id if case_project is not None else None
        if case_workspace_id is None:
            return None  # 图数据畸形——暴露为 404 而非 500

        if case_workspace_id != self._ctx.workspace_id:
            raise CrossWorkspaceLinkError(
                requirement_id=req.id,
                case_id=case.id,
                req_ws=self._ctx.workspace_id,
                case_ws=case_workspace_id,
            )

        existing = await self._repo.find_link(req.id, case.id)
        if existing is not None:
            # 幂等：重复 POST 返回现有链接，不写
            # 审计也不发 WS 事件（没有真实状态变化）。
            return RequirementLinkResult(
                link=existing,
                ws_event="requirement.link.created",
                ws_payload={
                    "requirementId": req.id,
                    "publicId": req.public_id,
                    "caseId": case.id,
                    "casePublicId": case.public_id,
                    "idempotent": True,
                },
            )

        link = await self._repo.create_link(req.id, case.id)
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="requirement.link_created",
            resource_type="requirement_link",
            resource_id=link.id,
            metadata={
                "requirementId": req.id,
                "publicId": req.public_id,
                "caseId": case.id,
                "casePublicId": case.public_id,
            },
        )
        return RequirementLinkResult(
            link=link,
            ws_event="requirement.link.created",
            ws_payload={
                "requirementId": req.id,
                "publicId": req.public_id,
                "caseId": case.id,
                "casePublicId": case.public_id,
            },
        )

    async def delete_link(self, req_id: str, case_id: str) -> bool | None:
        """移除一个关联。需求越界时返回 ``None``（路由 → 404）。

                删除成功返回 ``True``，不存在关联返回 ``False``
                （路由 → 404）。审计 + WS 事件只在 True 路径触发。
        """
        req = await self._load_in_scope(req_id)
        if req is None:
            return None

        link = await self._repo.find_link(req.id, case_id)
        if link is None:
            return False

        link_id = link.id
        await self._repo.delete_link(req.id, case_id)
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="requirement.link_deleted",
            resource_type="requirement_link",
            resource_id=link_id,
            metadata={
                "requirementId": req.id,
                "publicId": req.public_id,
                "caseId": case_id,
            },
        )
        return True


__all__ = [
    "CrossWorkspaceLinkError",
    "RequirementLinkResult",
    "RequirementWriteResult",
    "RequirementWriteService",
]
