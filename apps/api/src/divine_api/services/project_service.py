"""ProjectService——工作区作用域的读取 CRUD + M1d-5 写入。

写入路径（M1d-5）：``create``（slug 自动生成 + 冲突重试）、
``update``（元数据补丁，带不可变 slug 守卫 + 门禁套件
校验）、``soft_delete_with_cascade``（在单个事务内级联墓碑化套件 +
用例）、``restore``（清除项目墓碑；
子行保持墓碑状态）。

每个写方法开启由调用方拥有的单个事务（路由
提交）、调用 repo、写审计，并填好 WS 事件辅助，供
路由在提交后触发，使订阅者绝不会看到一次
已回滚写入的幽灵事件。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

from sqlalchemy.exc import IntegrityError
from divine_db.audit import write_audit
from divine_db.models.project import Project
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.suites import SuiteRepo
from divine_shared.schemas.responses import ProjectOut

from divine_api.deps.scope import TenantContext
from divine_api.utils.slug import slugify

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from divine_api.schemas.project import ProjectCreate, ProjectUpdate


class SlugConflictError(Exception):
    """(workspace_id, slug) 组合已被占用时抛出。

        路由把它转成 409 ``DUPLICATE_PROJECT_SLUG``，
        并把出错的 ``slug`` 放进 ``details``。
    """

    def __init__(self, slug: str) -> None:
        super().__init__(f"project slug {slug!r} already in use in this workspace")
        self.slug = slug


class ImmutableSlugError(Exception):
    """PATCH /projects/:id 携带 ``slug`` 字段时抛出。

        按 docs/API.md §3.2，slug 在创建时即固定，使外部链接
        （CI 徽章、需求追溯矩阵）保持有效。重命名
        项目本身可以通过 ``name`` 字段进行。
    """

    def __init__(self) -> None:
        super().__init__("project slug is immutable; create a new project to rename it")


class InvalidGatingSuiteError(Exception):
    """``gating_suite_id`` 不属于目标项目时抛出。

        路由把它转成 400 ``INVALID_GATING_SUITE``，并把
        出错的 ``suiteId`` 与期望的 ``projectId`` 放进 ``details``。
    """

    def __init__(self, *, suite_id: str, project_id: str) -> None:
        super().__init__(f"suite {suite_id!r} does not belong to project {project_id!r}")
        self.suite_id = suite_id
        self.project_id = project_id


class ConfirmCascadeRequiredError(Exception):
    """DELETE 缺少 ``confirmCascade=true`` 且项目有子行时抛出。

        按 M1d 错误矩阵，路由把它转成 409 ``CONFIRM_CASCADE_REQUIRED``，
        并带上 ``details.suiteCount`` / ``details.caseCount`` / ``details.resourceType=
        "project"``。
    """

    def __init__(self, *, suite_count: int, case_count: int) -> None:
        super().__init__("delete requires confirmCascade=true — project has child resources")
        self.suite_count = suite_count
        self.case_count = case_count


class ProjectWriteResult(NamedTuple):
    """结果包：读取 DTO + 路由应发出的 WS 事件。

        把 WS 事件留在带外（而不是让服务直接发布）
        使路由可以等事务提交后再广播——订阅者绝不会
        观察到一次已回滚写入的幽灵事件。
    """

    project: ProjectOut
    ws_event: str
    ws_payload: dict[str, object]


# 自动生成 slug 时的最大冲突重试次数。repo 的
# ``UniqueConstraint`` 会在冒泡前重试一个后缀（-2）；把上限
# 调高只是把前端终须渲染的 409 信封往后推。
_SLUG_RETRY_SUFFIX = "-2"


class ProjectService:
    def __init__(self, ctx: TenantContext, repo: ProjectRepo) -> None:
        self._ctx = ctx
        self._repo = repo

    @property
    def _session(self) -> AsyncSession:
        return self._repo.session

    async def list(self) -> list[ProjectOut]:
        rows = await self._repo.list_by_workspace(self._ctx.workspace_id)
        return [ProjectOut.model_validate(r) for r in rows]

    async def get_by_id(self, project_id: str) -> ProjectOut | None:
        row = await self._repo.get_active_by_id(project_id)
        if row is None or row.workspace_id != self._ctx.workspace_id:
            return None
        return ProjectOut.model_validate(row)

    # ------------------------------------------------------------------
    # 写入路径（M1d-5）
    # ------------------------------------------------------------------

    async def _next_slug(self, requested: str | None, *, name: str) -> str:
        """选出要写入的 slug。

                * 显式 ``requested`` 优先（冲突处理由调用方掌控）。
                * 否则经 :func:`slugify` 从 ``name`` 推导。若推导出的
                  slug 已被占用，先试一次 ``<slug>-2``，再让调用方看到
                  409。我们把重试上限保持在一个后缀，以免高负载下
                  病态的后缀遍历——见 plan-05b § 任务 M1d-5 实现。
        """
        if requested is not None and requested.strip():
            return requested.strip()
        base = slugify(name)
        existing = await self._repo.get_by_slug(self._ctx.workspace_id, base)
        if existing is None:
            return base
        candidate = base + _SLUG_RETRY_SUFFIX
        # 64 是列宽；若后缀溢出则回退裁剪。
        if len(candidate) > 64:
            candidate = base[: 64 - len(_SLUG_RETRY_SUFFIX)] + _SLUG_RETRY_SUFFIX
        return candidate

    async def create(self, body: ProjectCreate) -> ProjectWriteResult:
        """在活跃工作区下创建一个项目。

                Slug 自动生成：若请求体省略 ``slug``，我们从 ``name`` 推导，
                并在冲突时用一个 ``-2`` 后缀重试一次。第二次冲突
                会以 :class:`SlugConflictError` 冒泡，供路由构造
                规范的 409 ``DUPLICATE_PROJECT_SLUG`` 信封。
        """
        slug = await self._next_slug(body.slug, name=body.name)
        project = Project(
            workspace_id=self._ctx.workspace_id,
            slug=slug,
            name=body.name,
            description=body.description,
        )
        self._session.add(project)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            # 以类型化错误冒泡，使路由映射为 409——但仅在
            # 失败来自 slug 唯一性约束时。其他完整性
            # 失败（例如工作区外键违反）一律重新抛出。
            await self._session.rollback()
            # PostgreSQL 提供约束名。SQLite 只报告冲突的列。
            reason = str(exc.orig)
            if "uq_projects_workspace_slug" in reason or reason == (
                "UNIQUE constraint failed: projects.workspace_id, projects.slug"
            ):
                raise SlugConflictError(slug) from exc
            raise

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="project.created",
            resource_type="project",
            resource_id=project.id,
            metadata={"slug": project.slug, "name": project.name},
        )
        return ProjectWriteResult(
            project=ProjectOut.model_validate(project),
            ws_event="project.created",
            ws_payload={
                "projectId": project.id,
                "slug": project.slug,
                "name": project.name,
            },
        )

    async def _load_active_in_scope(self, project_id: str) -> Project | None:
        """返回属于活跃工作区的活跃项目，否则返回 ``None``。"""
        project = await self._repo.get_active_by_id(project_id)
        if project is None or project.workspace_id != self._ctx.workspace_id:
            return None
        return project

    async def _validate_gating_suite(self, project_id: str, suite_id: str) -> None:
        """``suite_id`` 不属于本项目时抛 :class:`InvalidGatingSuiteError`。

                门禁套件必须存在，且位于 ``project_id`` 之下。跨项目
                指派会让 webhook 针对另一个团队的套件设门禁
                ——前端选择器已按项目过滤，但 API 守卫
                才是事实来源检查。
        """
        suite_repo = SuiteRepo(self._session)
        suite = await suite_repo.get_by_id(suite_id)
        if suite is None or suite.project_id != project_id:
            raise InvalidGatingSuiteError(suite_id=suite_id, project_id=project_id)

    async def update(self, project_id: str, body: ProjectUpdate) -> ProjectWriteResult | None:
        """打元数据补丁；``gating_suite_id`` 校验为项目内。

                项目不存在 / 跨工作区时返回 ``None``（路由
                映射为 404）。载荷携带 ``slug`` 字段时抛
                :class:`ImmutableSlugError`——slug 在创建时即固定。
        """
        payload = body.model_dump(exclude_unset=True, by_alias=False)
        if "slug" in payload and payload["slug"] is not None:
            raise ImmutableSlugError

        project = await self._load_active_in_scope(project_id)
        if project is None:
            return None

        changed_fields: list[str] = []
        gating_changed = False
        if "name" in payload and payload["name"] is not None:
            project.name = payload["name"]
            changed_fields.append("name")
        if "description" in payload:
            project.description = payload["description"]
            changed_fields.append("description")
        if "default_mcp_routing" in payload and payload["default_mcp_routing"] is not None:
            routing: dict[str, Any] = payload["default_mcp_routing"]
            project.default_mcp_routing = routing
            changed_fields.append("default_mcp_routing")
        if "gating_suite_id" in payload:
            new_suite_id = payload["gating_suite_id"]
            if new_suite_id is not None:
                await self._validate_gating_suite(project.id, new_suite_id)
            project.gating_suite_id = new_suite_id
            changed_fields.append("gating_suite_id")
            gating_changed = True

        await self._session.flush()

        if changed_fields:
            await write_audit(
                self._session,
                workspace_id=self._ctx.workspace_id,
                user_id=self._ctx.user_id,
                action="project.updated",
                resource_type="project",
                resource_id=project.id,
                metadata={"fields": changed_fields},
            )
        if gating_changed:
            await write_audit(
                self._session,
                workspace_id=self._ctx.workspace_id,
                user_id=self._ctx.user_id,
                action="project.gating_suite_changed",
                resource_type="project",
                resource_id=project.id,
                metadata={"suiteId": project.gating_suite_id},
            )
        return ProjectWriteResult(
            project=ProjectOut.model_validate(project),
            ws_event="project.updated",
            ws_payload={
                "projectId": project.id,
                "fields": changed_fields,
            },
        )

    async def soft_delete_with_cascade(
        self, project_id: str, *, confirm_cascade: bool
    ) -> ProjectWriteResult | None:
        """软删除项目（确认后级联子套件 + 用例）。

                级联预检针对活跃子行的实时计数运行；
                若 ``confirm_cascade`` 为 False 且 suite_count > 0，
                则抛 :class:`ConfirmCascadeRequiredError`，带上 ``suite_count`` +
                ``case_count``，供路由构造规范信封。
                空项目（零活跃套件）立即软删除。
        """
        project = await self._load_active_in_scope(project_id)
        if project is None:
            return None

        suite_count = await self._repo.count_active_suites(project.id)
        case_count = await self._repo.count_active_cases(project.id)
        if suite_count > 0 and not confirm_cascade:
            raise ConfirmCascadeRequiredError(suite_count=suite_count, case_count=case_count)

        (
            project_touched,
            cascaded_suites,
            cascaded_cases,
        ) = await self._repo.soft_delete_with_cascade(project.id)
        if not project_touched:
            # 竞态：在活跃项目加载与批量 UPDATE 之间，另一个写入者
            # 把它墓碑化了。按未找到处理，使路由发出 404
            # （幂等）。
            return None

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="project.soft_deleted_with_cascade",
            resource_type="project",
            resource_id=project.id,
            metadata={
                "cascadedSuiteIds": cascaded_suites,
                "cascadedCaseIds": cascaded_cases,
                "suiteCount": len(cascaded_suites),
                "caseCount": len(cascaded_cases),
            },
        )
        await self._session.refresh(project)
        return ProjectWriteResult(
            project=ProjectOut.model_validate(project),
            ws_event="project.deleted",
            ws_payload={
                "projectId": project.id,
                "cascadedSuiteIds": cascaded_suites,
                "cascadedCaseIds": cascaded_cases,
            },
        )

    async def restore(self, project_id: str) -> ProjectWriteResult | None:
        """清除项目上的 ``deleted_at``（子行保持墓碑状态）。

                项目不存在或位于其他工作区时返回 ``None``
                （路由映射为 404）。按 ``docs/API.md §3.2``，子行保持墓碑——
                需分别经 ``POST /suites/:id/restore`` /
                ``POST /test-cases/:id/restore`` 恢复。
        """
        project = await self._repo.get_by_id(project_id)
        if project is None or project.workspace_id != self._ctx.workspace_id:
            return None

        was_deleted = project.deleted_at is not None
        if was_deleted:
            await self._repo.restore(project.id)
            await write_audit(
                self._session,
                workspace_id=self._ctx.workspace_id,
                user_id=self._ctx.user_id,
                action="project.restored",
                resource_type="project",
                resource_id=project.id,
                metadata={"slug": project.slug},
            )
        await self._session.refresh(project)
        return ProjectWriteResult(
            project=ProjectOut.model_validate(project),
            ws_event="project.restored",
            ws_payload={
                "projectId": project.id,
                "slug": project.slug,
            },
        )

    # M1d-5 级联删除检查辅助，供路由的级联门禁使用（路由
    # 可能想在 409 信封里带套件/用例计数而无需重查）。
    async def cascade_counts(self, project_id: str) -> tuple[int, int] | None:
        """返回活跃项目的 ``(suite_count, case_count)``，或 ``None``。

                供路由在不重新加载项目的情况下构造 ``CONFIRM_CASCADE_REQUIRED``
                信封。项目跨工作区或已墓碑化时返回 ``None``。
        """
        project = await self._load_active_in_scope(project_id)
        if project is None:
            return None
        return (
            await self._repo.count_active_suites(project.id),
            await self._repo.count_active_cases(project.id),
        )
