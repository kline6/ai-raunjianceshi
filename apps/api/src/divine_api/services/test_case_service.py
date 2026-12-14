"""TestCaseService——测试用例域的读取 + M1d-2 写入 API。

读取路径（M1a）：``list``/``get_by_id_with_steps`` 沿 测试集 -> 项目 ->
工作区 逐级限定，跨工作区 id 返回 ``None``（路由映射为 404），使
调用方无法枚举不属于自己的测试用例是否存在。

写入路径（M1d-2）：``create``、``update``、``replace_steps``、``append_step``、
``duplicate``。每个方法开启一个由调用方拥有的单一事务（路由
提交），运行按步骤校验器（``test_case_validator.validate_steps``），
经仓储施加变更，并写入一条显式 ``write_audit``
行，外加一个类型化 WS 事件辅助，供路由在 ``Request`` 绑定的
发布中使用。

路由保持轻薄——它只处理 HTTP 管道：校验
``If-Unmodified-Since`` 前置条件、把 :class:`StepValidationError`
各子类型映射为标准的 ``docs/API.md §3`` 错误信封，并在提交后
广播 WS 事件，使订阅者绝不会看到一次已回滚写入的幽灵事件。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from copy import deepcopy
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from sqlalchemy import select
from divine_db.audit import coerce_user_id, write_audit
from divine_db.models.case import CaseTag, TestCase, TestStep
from divine_db.models.project import Suite
from divine_db.models.run import Run as RunRow
from divine_db.models.test_strategy import TestStrategy
from divine_db.public_id import set_workspace_id
from divine_db.repositories.mcp_providers import McpProviderRepo
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.suites import SuiteRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_shared.domain.enums import CaseSource, CaseStatus, Priority, RunTrigger
from divine_shared.schemas.responses import TestCaseDetailOut, TestCaseOut, TestStepOut
from divine_shared.text import derive_slug, derive_title

from divine_api.deps.scope import TenantContext
from divine_api.services.project_scope import project_belongs_to_workspace
from divine_api.services.run_service import RunService
from divine_api.services.test_case_validator import validate_steps

if TYPE_CHECKING:
    from divine_api.schemas.test_case import (
        StepAppend,
        StepCreate,
        TestCaseCreate,
        TestCaseUpdate,
    )


def _replace_case_data(case: TestCase, find_text: str, replace_with: str, target: str) -> bool:
    """只替换文本值。直接替换 JSON 串会漏掉中文或改坏键名、数字和转义。"""
    if find_text == replace_with:
        return False

    def replace_value(value: object, field: str = "") -> object:
        if isinstance(value, dict):
            return {k: replace_value(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [replace_value(v, field) for v in value]
        if not isinstance(value, str):
            return value
        if target == "url" and not (
            field.lower().endswith(("url", "uri", "href"))
            or value.startswith(("http://", "https://", "//"))
        ):
            return value
        return value.replace(find_text, replace_with)

    modified = False
    for step in case.steps:
        if target in ("all", "text"):
            action = step.action.replace(find_text, replace_with)
            expected = step.expected.replace(find_text, replace_with)
            if (action, expected) != (step.action, step.expected):
                step.action, step.expected = action, expected
                modified = True
        if target == "text":
            continue
        if step.code:
            try:
                payload = json.loads(step.code)
            except json.JSONDecodeError:
                code = step.code.replace(find_text, replace_with)
            else:
                updated = replace_value(payload)
                code = json.dumps(updated, ensure_ascii=False) if updated != payload else step.code
            if code != step.code:
                step.code = code
                modified = True
        if step.data:
            data = {k: replace_value(v, k) for k, v in step.data.items()}
            if data != step.data:
                step.data = data
                modified = True

    if target != "text" and case.dataset_rows:
        rows = [
            {k: v if k == "id" and "values" in row else replace_value(v, k) for k, v in row.items()}
            for row in case.dataset_rows
        ]
        if rows != case.dataset_rows:
            case.dataset_rows = rows
            modified = True
    return modified


class ConcurrentModificationError(Exception):
    """当 ``If-Unmodified-Since`` 早于 ``test_cases.updated_at`` 时抛出。"""

    def __init__(self, *, case_id: str, public_id: str, server_updated_at: datetime) -> None:
        super().__init__("test case was modified by another client")
        self.case_id = case_id
        self.public_id = public_id
        self.server_updated_at = server_updated_at


class CaseWriteResult(NamedTuple):
    """结果包：详情载荷 + 路由应发出的 WS 事件。

        把 WS 事件留在带外（而不是让服务直接发布）
        使路由可以等事务提交后再广播——
        订阅者绝不会观察到一次已回滚写入的幽灵事件。
    """

    detail: TestCaseDetailOut
    ws_event: str
    ws_payload: dict[str, object]


class CaseLifecycleResult(NamedTuple):
    """软删除 / 恢复结果——没有详情体，只有 WS 事件。

        DELETE 返回无体的 204；恢复按 ``docs/API.md §3.3`` 返回 204。
        提交后路由只需要 WS 事件 + 载荷；生命周期
        状态本身可通过后续 ``GET`` 请求观察。
    """

    ws_event: str
    ws_payload: dict[str, object]
    audit_action: str
    transitioned: bool


class BulkLimitExceededError(Exception):
    """``POST /test-cases/bulk-update`` 收到的 id 超过上限（100）。"""

    def __init__(self, *, received: int, limit: int) -> None:
        super().__init__(f"bulk-update accepts at most {limit} ids per request")
        self.received = received
        self.limit = limit


class CrossWorkspaceIdsError(Exception):
    """``POST /test-cases/bulk-update`` 请求体混入了跨工作区的 id。"""

    def __init__(self, *, offending_ids: list[str]) -> None:
        super().__init__("bulk-update ids span multiple workspaces or do not exist")
        self.offending_ids = offending_ids


class InvalidBulkTargetSuiteError(Exception):
    """``move_to_suite`` 的目标位于其他工作区（或不存在）。"""

    def __init__(self, *, suite_id: str) -> None:
        super().__init__("move_to_suite target suite is not in the caller's workspace")
        self.suite_id = suite_id


class BulkPerCaseAudit(NamedTuple):
    """每个用例的审计 + 提交后要发出的 WS 事件载荷。"""

    audit_id: str
    case_id: str
    public_id: str
    ws_event: str
    ws_payload: dict[str, object]


class BulkUpdateResult(NamedTuple):
    """:meth:`TestCaseService.bulk_update` 返回的结果包。

        ``audits`` 为每个受影响的用例保留一条记录；路由提交事务后
        返回 ``{updated, audit_ids}`` 并发出 WS 事件。
    """

    affected_count: int
    audits: list[BulkPerCaseAudit]


class TestCaseService:
    __test__ = False  # 不是 pytest 测试类

    def __init__(
        self,
        ctx: TenantContext,
        repo: TestCaseRepo,
        suite_repo: SuiteRepo,
        project_repo: ProjectRepo,
    ) -> None:
        self._ctx, self._repo = ctx, repo
        self._suite_repo, self._project_repo = suite_repo, project_repo
        self._session = repo.session

    # ------------------------------------------------------------------
    # 作用域守卫
    # ------------------------------------------------------------------

    async def _suite_in_scope(self, suite_id: str) -> bool:
        suite = await self._suite_repo.get_by_id(suite_id)
        if suite is None:
            return False
        return await project_belongs_to_workspace(
            self._project_repo, suite.project_id, self._ctx.workspace_id
        )

    async def _load_case_in_scope(self, case_id: str) -> TestCase | None:
        case = await self._repo.get_by_id(case_id)
        if case is None or not await self._suite_in_scope(case.suite_id):
            return None
        if case.deleted_at is not None:
            return None
        return case

    async def _load_case_in_scope_including_deleted(self, case_id: str) -> TestCase | None:
        """与 :meth:`_load_case_in_scope` 相同，但**不**过滤墓碑行。

                供 M1d-3 软删除 / 恢复路径使用，使服务能
                区分「该行从未在此工作区存在」（404）与「该行
                存在但当前已删除」（幂等路径）。
        """
        case = await self._repo.get_by_id_including_deleted(case_id)
        if case is None or not await self._suite_in_scope(case.suite_id):
            return None
        return case

    # ------------------------------------------------------------------
    # 读取路径（M1a）
    # ------------------------------------------------------------------

    async def list(
        self,
        suite_id: str,
        *,
        status: CaseStatus | None = None,
        source: CaseSource | None = None,
        priority: Priority | None = None,
        tag: str | None = None,
        q: str | None = None,
        limit: int = 20,
        include_deleted: bool = False,
    ) -> list[TestCaseOut] | None:
        if not await self._suite_in_scope(suite_id):
            return None
        rows, _ = await self._repo.list_by_suite_filtered(
            suite_id,
            status=status,
            source=source,
            priority=priority,
            tag=tag,
            q=q,
            limit=limit,
            include_deleted=include_deleted,
        )
        return [TestCaseOut.model_validate(r) for r in rows]

    async def get_by_id_with_steps(self, case_id: str) -> TestCaseDetailOut | None:
        row = await self._repo.get_by_id(case_id)
        if row is None or not await self._suite_in_scope(row.suite_id):
            return None
        steps = await self._repo.get_steps(case_id)
        detail = TestCaseDetailOut.model_validate(row)
        detail.steps = [TestStepOut.model_validate(s) for s in steps]
        return detail

    # ------------------------------------------------------------------
    # 写入方法共用的辅助函数
    # ------------------------------------------------------------------

    async def _registered_mcp_names(self) -> set[str]:
        """返回为该工作区注册的 MCP 服务商名称集合。

                内置服务商（始终允许）由校验器追加——
                使按工作区的查询专注于用户安装的条目。
        """
        providers = await McpProviderRepo(self._session).list_by_workspace(self._ctx.workspace_id)
        return {p.name for p in providers}

    def _check_if_unmodified_since(
        self, case: TestCase, if_unmodified_since: datetime | None
    ) -> None:
        """若该头部早于 ``updated_at`` 则抛 :class:`ConcurrentModificationError`。

                头部缺失 → 后写者胜（docs/API.md §47 的 M1d-2 契约）。
                比较精度为整秒，因为 HTTP-date 头部不带
                亚秒精度；行时间戳会被向下取整到整秒，使
                同一瞬间的客户端不会在重新获取时触发 409。
        """
        if if_unmodified_since is None:
            return
        server_updated = case.updated_at
        # HTTP-date 精度为整秒。丢掉微秒，使刚重新
        # 获取的客户端（其头部 == 服务端时间戳）看到相等或更新的
        # 值，而不是早 1 微秒的值。
        if server_updated.microsecond:
            server_updated = server_updated.replace(microsecond=0)
        client_ts = if_unmodified_since
        if client_ts.microsecond:
            client_ts = client_ts.replace(microsecond=0)
        if client_ts < server_updated:
            raise ConcurrentModificationError(
                case_id=case.id,
                public_id=case.public_id,
                server_updated_at=case.updated_at,
            )

    async def _build_detail(self, case: TestCase) -> TestCaseDetailOut:
        """刷新 ``case`` + 载入其当前步骤并返回详情 DTO。

                若允许 ``TestCaseDetailOut.model_validate(case)`` 在 asyncpg 下
                自动加载，``case`` 的惰性 ``steps`` 关系会抛
                ``MissingGreenlet``。改为用显式列转储构建 DTO
                并挂上已急切加载的步骤。
        """
        await self._session.refresh(case)
        steps = await self._repo.get_steps(case.id)
        dump = TestCaseOut.model_validate(case).model_dump()
        dump["dataset_schema"] = case.dataset_schema
        dump["dataset_rows"] = case.dataset_rows
        detail = TestCaseDetailOut(
            **dump,
            steps=[TestStepOut.model_validate(step) for step in steps],
        )
        return detail

    # ------------------------------------------------------------------
    # 写入路径（M1d-2）
    # ------------------------------------------------------------------

    async def create(self, body: TestCaseCreate) -> CaseWriteResult | None:
        """原子创建一个测试用例 + 步骤 + 标签。

                目标测试集跨工作区时返回 ``None``——路由把它
                转成 404（**绝不** 403，以避免枚举预言机）。
        """
        if not await self._suite_in_scope(body.suite_id):
            return None
        if body.strategy_id is not None and not await self._strategy_in_scope(
            body.strategy_id, body.suite_id
        ):
            return None

        registered = await self._registered_mcp_names()
        validate_steps(body.steps, registered_mcp_names=registered)

        case = TestCase(
            workspace_id=self._ctx.workspace_id,
            suite_id=body.suite_id,
            name=body.name,
            # 手工创建携带的是人类可读名称——它**就是**标题。若有人
            # 粘进一个技术键，则推导出可读标题 + 保留该 slug。
            title=derive_title(body.name),
            slug=derive_slug(body.name),
            description=body.description,
            preconditions=body.preconditions,
            priority=body.priority,
            status=body.status,
            source=body.source,
            testing_approach=body.testing_approach,
            test_level=body.test_level,
            framework=body.framework,
            strategy_id=body.strategy_id,
            dataset_schema=body.dataset_schema,
            dataset_rows=body.dataset_rows,
        )
        set_workspace_id(case, self._ctx.workspace_id)
        self._session.add(case)
        await self._session.flush()

        # 步骤按数组顺序落位，``order_in_suite`` 采用 0 基放置——
        # 每行上显式的 ``order`` 字段反映 API 契约
        # （调用方可传 ``order``；我们遵从它；否则以数组位置
        # 为准）。重复 order 不可能出现，因为调用方留空时
        # 我们强制取数组位置。
        step_rows: list[TestStep] = []
        for index, step in enumerate(body.steps):
            step_order = step.order if step.order is not None else index
            step_rows.append(
                TestStep(
                    case_id=case.id,
                    order=step_order,
                    action=step.action,
                    expected=step.expected,
                    code=step.code,
                    data=step.data,
                    mcp_provider=step.mcp_provider,
                    target_kind=step.target_kind,
                )
            )
        if step_rows:
            await self._repo.add_steps(case.id, step_rows)

        if body.tags:
            await self._repo.replace_tags(case.id, body.tags)

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="test_case.created",
            resource_type="test_case",
            resource_id=case.id,
            metadata={
                "publicId": case.public_id,
                "suiteId": case.suite_id,
                "stepCount": len(step_rows),
            },
        )
        detail = await self._build_detail(case)
        return CaseWriteResult(
            detail=detail,
            ws_event="case.created",
            ws_payload={
                "caseId": case.id,
                "publicId": case.public_id,
                "suiteId": case.suite_id,
                "by": self._ctx.user_id,
            },
        )

    async def update(
        self,
        case_id: str,
        body: TestCaseUpdate,
        *,
        if_unmodified_since: datetime | None,
    ) -> CaseWriteResult | None:
        """打元数据补丁 + 替换标签；遵从 ``If-Unmodified-Since``。

                ``tags``（若提供）整体替换现有集合。其他字段
                仅在请求体中出现时才变更——Pydantic 的
                ``model_dump(exclude_unset=True)`` 区分「缺失」与
                「显式 null」。
        """
        case = await self._load_case_in_scope(case_id)
        if case is None:
            return None
        self._check_if_unmodified_since(case, if_unmodified_since)

        changed_fields: list[str] = []
        payload = body.model_dump(exclude_unset=True)
        strategy_id = payload.get("strategy_id")
        if strategy_id is not None and (
            not isinstance(strategy_id, str)
            or not await self._strategy_in_scope(strategy_id, case.suite_id)
        ):
            return None
        for field in (
            "name",
            "title",
            "description",
            "preconditions",
            "status",
            "priority",
            "testing_approach",
            "test_level",
            "framework",
            "strategy_id",
            "diff_threshold",
            "dataset_schema",
            "dataset_rows",
        ):
            if field in payload:
                setattr(case, field, payload[field])
                changed_fields.append(field)
        # 经遗留 ``name`` 字段重命名会同步显示标题，
        # 除非调用方显式设置了 ``title``。
        if "name" in payload and "title" not in payload:
            case.title = derive_title(payload["name"])
            changed_fields.append("title")
        if "tags" in payload:
            tag_list = payload["tags"] or []
            await self._repo.replace_tags(case.id, tag_list)
            changed_fields.append("tags")

        await self._session.flush()
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="test_case.updated",
            resource_type="test_case",
            resource_id=case.id,
            metadata={"fields": changed_fields, "publicId": case.public_id},
        )
        detail = await self._build_detail(case)
        return CaseWriteResult(
            detail=detail,
            ws_event="case.updated",
            ws_payload={
                "caseId": case.id,
                "publicId": case.public_id,
                "fields": changed_fields,
            },
        )

    async def _strategy_in_scope(self, strategy_id: str, suite_id: str) -> bool:
        return (
            await self._session.scalar(
                select(TestStrategy.id)
                .join(Suite, Suite.project_id == TestStrategy.project_id)
                .where(
                    TestStrategy.id == strategy_id,
                    TestStrategy.workspace_id == self._ctx.workspace_id,
                    Suite.id == suite_id,
                )
            )
            is not None
        )

    async def replace_steps(
        self,
        case_id: str,
        steps: Sequence[StepCreate],
        *,
        if_unmodified_since: datetime | None,
    ) -> CaseWriteResult | None:
        """在单个事务内原子替换步骤。

                校验在删除**之前**运行，因此非法载荷会保持
                现有步骤列表完整（无破坏性写入）。删除 + 插入之后，
                用例行的 ``updated_at`` 会经 :class:`TimestampMixin` 的 ``onupdate``
                钩子自动推进，因为我们改动了 ``order_in_suite``（一次空转自写）——
                这是显式的，使下游的 ``If-Unmodified-Since`` 检查能看到新时间戳。
        """
        case = await self._load_case_in_scope(case_id)
        if case is None:
            return None
        self._check_if_unmodified_since(case, if_unmodified_since)

        registered = await self._registered_mcp_names()
        validate_steps(steps, registered_mcp_names=registered)

        await self._repo.delete_steps(case.id)
        rebuilt: list[TestStep] = []
        for index, step in enumerate(steps):
            step_order = step.order if step.order is not None else index
            rebuilt.append(
                TestStep(
                    case_id=case.id,
                    order=step_order,
                    action=step.action,
                    expected=step.expected,
                    code=step.code,
                    data=step.data,
                    mcp_provider=step.mcp_provider,
                    target_kind=step.target_kind,
                )
            )
        if rebuilt:
            await self._repo.add_steps(case.id, rebuilt)

        # 即使没有任何元数据列变化，也强制 ``updated_at`` 推进
        # （只改步骤本身不会推进父行时间戳）
        # 。把 ``order_in_suite`` 改成自身是一次空转写入，
        # SQLAlchemy 监听器会把它当作真实更新，从而触发时间戳
        # 混入类的 ``onupdate`` 回调。
        case.order_in_suite = case.order_in_suite
        await self._session.flush()

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="test_case.steps.replaced",
            resource_type="test_case",
            resource_id=case.id,
            metadata={"publicId": case.public_id, "stepCount": len(rebuilt)},
        )
        detail = await self._build_detail(case)
        return CaseWriteResult(
            detail=detail,
            ws_event="case.steps.replaced",
            ws_payload={
                "caseId": case.id,
                "publicId": case.public_id,
                "stepCount": len(rebuilt),
            },
        )

    async def append_step(self, case_id: str, step: StepAppend) -> CaseWriteResult | None:
        """用 ``SELECT MAX(order) FOR UPDATE`` 追加一个步骤，防止竞态。

                针对同一用例的两个并发追加会经行级锁串行化
                （见 :meth:`TestCaseRepo.next_step_order_locked`），因此谁都
                不会覆盖对方的 order。先校验——非法步骤从不去争锁。
        """
        case = await self._load_case_in_scope(case_id)
        if case is None:
            return None

        registered = await self._registered_mcp_names()
        validate_steps([step], registered_mcp_names=registered)

        next_order = await self._repo.next_step_order_locked(case.id)
        new_step = TestStep(
            case_id=case.id,
            order=next_order,
            action=step.action,
            expected=step.expected,
            code=step.code,
            data=step.data,
            mcp_provider=step.mcp_provider,
            target_kind=step.target_kind,
        )
        await self._repo.add_steps(case.id, [new_step])

        case.order_in_suite = case.order_in_suite
        await self._session.flush()

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="test_case.steps.appended",
            resource_type="test_step",
            resource_id=new_step.id,
            metadata={"publicId": case.public_id, "order": next_order},
        )
        detail = await self._build_detail(case)
        return CaseWriteResult(
            detail=detail,
            ws_event="case.steps.replaced",  # 前端会重渲染整个步骤列表
            ws_payload={
                "caseId": case.id,
                "publicId": case.public_id,
                "stepCount": len(detail.steps),
            },
        )

    async def reorder_steps(
        self,
        case_id: str,
        step_ids_in_order: Sequence[str],
        *,
        if_unmodified_since: datetime | None,
    ) -> tuple[CaseWriteResult, None] | None:
        """原子重排现有步骤（docs/API.md §3.3 重排）。

                校验提交的 id 集合恰好等于该用例当前的步骤
                id——不匹配则以 400 暴露，带 ``details.missing`` /
                ``details.duplicate`` / ``details.unknown`` 键，由类型化的
                :class:`StepReorderMismatchError` 承载。
        """
        case = await self._load_case_in_scope(case_id)
        if case is None:
            return None
        self._check_if_unmodified_since(case, if_unmodified_since)

        existing_ids = set(await self._repo.step_ids(case.id))
        submitted = list(step_ids_in_order)
        submitted_set = set(submitted)
        duplicates = sorted(id_ for id_ in submitted_set if submitted.count(id_) > 1)
        missing = sorted(existing_ids - submitted_set)
        unknown = sorted(submitted_set - existing_ids)
        if duplicates or missing or unknown:
            raise StepReorderMismatchError(duplicates=duplicates, missing=missing, unknown=unknown)

        steps = list(
            (await self._session.scalars(select(TestStep).where(TestStep.case_id == case.id))).all()
        )
        by_id: dict[str, TestStep] = {s.id: s for s in steps}
        # 两遍写入以绕开 ``uq_test_steps_case_order`` 唯一
        # 约束：先把每一行抬到临时负数槽位，
        # 从而在最终正数赋值落位前释放每个目标槽位。
        # Postgres 的延迟约束会更干净，但该约束是
        # 立即生效的；这种做法保持在一个事务内，
        # 且不碰 DDL。
        for offset, step_id in enumerate(submitted):
            by_id[step_id].order = -1 - offset
        await self._session.flush()
        for new_order, step_id in enumerate(submitted):
            by_id[step_id].order = new_order

        case.order_in_suite = case.order_in_suite
        await self._session.flush()

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="test_case.steps.reordered",
            resource_type="test_case",
            resource_id=case.id,
            metadata={"publicId": case.public_id, "stepCount": len(submitted)},
        )
        detail = await self._build_detail(case)
        return (
            CaseWriteResult(
                detail=detail,
                ws_event="case.steps.replaced",
                ws_payload={
                    "caseId": case.id,
                    "publicId": case.public_id,
                    "stepCount": len(submitted),
                },
            ),
            None,
        )

    async def trigger_adhoc_run(self, case_id: str) -> RunRow | None:
        """校验并经 M1c :class:`RunService.create_run` 入队一次单用例执行。

                预检会重跑按步骤校验。共享的执行门禁另外
                要求工作区 LLM 保持已校验状态。失败会原样冒泡类型化
                校验器异常（路由映射为标准信封），且不会创建
                ``runs`` 行。

                跨工作区 / 已软删除的用例 id 返回 ``None``，使路由
                转成 404 且不构成枚举预言机。
        """
        case = await self._load_case_in_scope(case_id)
        if case is None:
            return None

        suite = await self._suite_repo.get_by_id(case.suite_id)
        if suite is None:
            return None  # pragma: no cover —— 作用域检查已载入测试集

        steps = await self._repo.get_steps(case.id)
        registered = await self._registered_mcp_names()
        validate_steps(steps, registered_mcp_names=registered)

        run_service = RunService(self._ctx, RunRepo(self._session), self._project_repo)
        run = await run_service.create_run(
            project_id=suite.project_id,
            name=f"Ad-hoc: {case.title}",
            selection=[{"case_id": case.id}],
            branch=None,
            commit_sha=None,
            env="staging",
            trigger=RunTrigger.MANUAL,
            user_id=self._ctx.user_id,
            mcp_routing_override=None,
        )
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="test_case.run_now",
            resource_type="test_case",
            resource_id=case.id,
            metadata={
                "publicId": case.public_id,
                "runId": run.id,
                "runPublicId": run.public_id,
            },
        )
        return run

    async def duplicate(self, case_id: str) -> CaseWriteResult | None:
        """把该用例 + 其全部步骤 + 标签克隆到**同一个**测试集。

                新的公开 id（由 ``before_insert`` 监听器分配）。名称按 UI_SPEC
                追加 ``" (Copy)"`` 后缀。执行 / 缺陷**不会**被克隆——
                只克隆静态规格。
        """
        case = await self._load_case_in_scope(case_id)
        if case is None:
            return None

        clone = TestCase(
            workspace_id=self._ctx.workspace_id,
            suite_id=case.suite_id,
            name=f"{case.name} (Copy)",
            title=f"{case.title} (Copy)",
            slug=None,  # 手工克隆不再绑定生成的键
            description=case.description,
            preconditions=case.preconditions,
            priority=case.priority,
            status=case.status,
            source=case.source,
            testing_approach=case.testing_approach,
            test_level=case.test_level,
            framework=case.framework,
            strategy_id=case.strategy_id,
            diff_threshold=case.diff_threshold,
            dataset_schema=deepcopy(case.dataset_schema),
            dataset_rows=deepcopy(case.dataset_rows),
        )
        set_workspace_id(clone, self._ctx.workspace_id)
        self._session.add(clone)
        await self._session.flush()

        original_steps = await self._repo.get_steps(case.id)
        cloned_steps = [
            TestStep(
                case_id=clone.id,
                order=s.order,
                action=s.action,
                expected=s.expected,
                code=s.code,
                data=deepcopy(s.data),
                mcp_provider=s.mcp_provider,
                target_kind=s.target_kind,
            )
            for s in original_steps
        ]
        if cloned_steps:
            await self._repo.add_steps(clone.id, cloned_steps)

        original_tags = await self._repo.get_tags(case.id)
        if original_tags:
            await self._repo.replace_tags(clone.id, original_tags)

        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="test_case.duplicated",
            resource_type="test_case",
            resource_id=clone.id,
            metadata={
                "sourceCaseId": case.id,
                "sourcePublicId": case.public_id,
                "publicId": clone.public_id,
            },
        )
        detail = await self._build_detail(clone)
        return CaseWriteResult(
            detail=detail,
            ws_event="case.created",
            ws_payload={
                "caseId": clone.id,
                "publicId": clone.public_id,
                "suiteId": clone.suite_id,
                "by": self._ctx.user_id,
            },
        )

    # ------------------------------------------------------------------
    # M1d-7 批量更新
    # ------------------------------------------------------------------

    async def bulk_update(
        self,
        body: object,
    ) -> BulkUpdateResult:
        """在一个事务内对 ``≤100`` 个测试用例执行批量操作。

                校验顺序（每一步都以类型化异常短路）：
                  1. ``len(ids) > 100`` 时抛 ``BulkLimitExceededError``。
                  2. 任一 id 缺失或属于其他工作区时抛
                     ``CrossWorkspaceIdsError``——响应体列出每个越界 id，便于前端
                     高亮它们。
                  3. ``move_to_suite`` 指向调用方工作区之外的测试集时
                     抛 ``InvalidBulkTargetSuiteError``。

                成功后服务施加该操作，为每个受影响的用例实例化一条
                :class:`AuditLog` 行（使响应能返回
                ``audit_ids``），并返回 :class:`BulkUpdateResult`，其
                ``audits`` 列表驱动提交后的 WS 广播。
        """
        from divine_db.ids import new_id
        from divine_db.models.audit import AuditLog

        from divine_api.schemas.test_case import (
            BULK_LIMIT,
            BulkAction,
            BulkAddTagsRequest,
            BulkBatchBindVariableRequest,
            BulkBatchReplaceDataRequest,
            BulkDeleteRequest,
            BulkMoveToSuiteRequest,
            BulkRemoveTagsRequest,
            BulkSetPriorityRequest,
        )

        # Pydantic 判别器已把请求体收窄为单个变体——
        # 下面分派前把静态类型放宽回联合类型。
        ids_attr = getattr(body, "ids", None)
        action_attr = getattr(body, "action", None)
        if not isinstance(ids_attr, list) or action_attr is None:
            raise TypeError("bulk_update received an unexpected body shape")
        ids: list[str] = list(ids_attr)
        action: BulkAction = action_attr

        if len(ids) > BULK_LIMIT:
            raise BulkLimitExceededError(received=len(ids), limit=BULK_LIMIT)

        # 跨工作区检查快速失败：任一 id 缺失或属于其他
        # 工作区都会落入 ``offending_ids``。我们把「缺失」与「工作区不对」
        # 同等对待，使响应绝不泄露调用方本无
        # 权限看到的外部用例的存在性。
        ws_for = await self._repo.workspace_ids_for(ids)
        offending = [cid for cid in ids if ws_for.get(cid) != self._ctx.workspace_id]
        if offending:
            raise CrossWorkspaceIdsError(offending_ids=offending)

        # 载入活跃用例，以便把 ``publicId`` 写进审计 + WS
        # 载荷。墓碑行被排除——批量操作只作用于
        # 活跃用例（对已墓碑行重复施加软删除
        # 本来也是空转）。
        cases = await self._repo.list_active_by_ids(ids)
        by_id: dict[str, TestCase] = {c.id: c for c in cases}

        # ------------------------------------------------------------------
        # 按动作执行
        # ------------------------------------------------------------------
        affected_ids: list[str] = []
        audit_action: str
        ws_event: str
        extra_payload: dict[str, object] = {}

        if action is BulkAction.DELETE:
            assert isinstance(body, BulkDeleteRequest)
            deleted_at = datetime.now(UTC)
            affected_ids = list(
                await self._repo.bulk_soft_delete([c.id for c in cases], deleted_at=deleted_at)
            )
            audit_action = "test_case.bulk_deleted"
            ws_event = "case.deleted"
            extra_payload = {"deletedAt": deleted_at.isoformat()}
        elif action is BulkAction.MOVE_TO_SUITE:
            assert isinstance(body, BulkMoveToSuiteRequest)
            target_ws = await self._repo.suite_workspace_id(body.payload.target_suite_id)
            if target_ws != self._ctx.workspace_id:
                raise InvalidBulkTargetSuiteError(suite_id=body.payload.target_suite_id)
            affected_ids = list(
                await self._repo.bulk_move_to_suite(
                    [c.id for c in cases], target_suite_id=body.payload.target_suite_id
                )
            )
            audit_action = "test_case.bulk_moved"
            ws_event = "case.updated"
            extra_payload = {"targetSuiteId": body.payload.target_suite_id}
        elif action is BulkAction.SET_PRIORITY:
            assert isinstance(body, BulkSetPriorityRequest)
            affected_ids = list(
                await self._repo.bulk_set_priority(
                    [c.id for c in cases], priority=body.payload.priority
                )
            )
            audit_action = "test_case.bulk_priority_changed"
            ws_event = "case.updated"
            extra_payload = {"priority": body.payload.priority.value}
        elif action is BulkAction.ADD_TAGS:
            assert isinstance(body, BulkAddTagsRequest)
            affected_ids = list(
                await self._repo.bulk_add_tags([c.id for c in cases], tags=body.payload.tags)
            )
            audit_action = "test_case.bulk_tags_added"
            ws_event = "case.updated"
            extra_payload = {"tags": list(body.payload.tags)}
        elif action is BulkAction.REMOVE_TAGS:
            assert isinstance(body, BulkRemoveTagsRequest)
            affected_ids = list(
                await self._repo.bulk_remove_tags([c.id for c in cases], tags=body.payload.tags)
            )
            audit_action = "test_case.bulk_tags_removed"
            ws_event = "case.updated"
            extra_payload = {"tags": list(body.payload.tags)}
        elif action is BulkAction.BATCH_REPLACE_DATA:
            assert isinstance(body, BulkBatchReplaceDataRequest)
            find_text = body.payload.find_text
            replace_with = body.payload.replace_with
            target_field = body.payload.target_field
            affected_ids = []

            for c in cases:
                if _replace_case_data(c, find_text, replace_with, target_field):
                    affected_ids.append(c.id)

            audit_action = "test_case.bulk_batch_replace_data"
            ws_event = "case.updated"
            extra_payload = {
                "findText": find_text,
                "replaceWith": replace_with,
                "targetField": target_field,
            }
        elif action is BulkAction.BATCH_BIND_VARIABLE:
            assert isinstance(body, BulkBatchBindVariableRequest)
            bind_target_field = body.payload.target_field
            var_key = body.payload.variable_key
            var_token = f"{{{{{var_key}}}}}"
            affected_ids = []

            for c in cases:
                modified = False
                for step in c.steps:
                    step_data: dict[str, Any] = step.data if isinstance(step.data, dict) else {}
                    code_dict: dict[str, Any] = {}
                    if step.code:
                        try:
                            parsed_code = json.loads(step.code)
                            if isinstance(parsed_code, dict):
                                code_dict = parsed_code
                        except Exception:
                            code_dict = {}
                    args_obj = code_dict.get("arguments")
                    args: dict[str, Any] = args_obj if isinstance(args_obj, dict) else {}

                    should_bind = False
                    tool_name = str(code_dict.get("tool", "")).lower()
                    target_sel = str(args.get("target") or step_data.get("selector") or "")

                    if bind_target_field == "password":
                        if (
                            step_data.get("masked")
                            or "password" in step.action.lower()
                            or "password" in target_sel.lower()
                        ):
                            should_bind = True
                    elif bind_target_field == "username":
                        if (
                            "username" in step.action.lower()
                            or "email" in step.action.lower()
                            or "user" in step.action.lower()
                            or "username" in target_sel.lower()
                            or "email" in target_sel.lower()
                        ):
                            should_bind = True
                    elif (
                        bind_target_field == "url"
                        and (
                            "navigate" in tool_name
                            or "navigate" in step.action.lower()
                            or "url" in args
                        )
                    ) or (
                        bind_target_field == "text"
                        and ("type" in tool_name or "type" in step.action.lower() or "text" in args)
                    ):
                        should_bind = True

                    if should_bind:
                        old_val: object = None
                        # 更新代码参数
                        if isinstance(args, dict):
                            if (
                                bind_target_field in ("password", "username", "text")
                                and "text" in args
                            ):
                                old_val = args["text"]
                                args["text"] = var_token
                                code_dict["arguments"] = args
                                step.code = json.dumps(code_dict)
                                modified = True
                            elif bind_target_field == "url" and "url" in args:
                                old_val = args["url"]
                                args["url"] = var_token
                                code_dict["arguments"] = args
                                step.code = json.dumps(code_dict)
                                modified = True

                        # 温和地更新步骤动作描述
                        if old_val and isinstance(old_val, str) and old_val in step.action:
                            step.action = step.action.replace(old_val, var_token)
                            modified = True
                        elif bind_target_field == "password":
                            step.action = f"Type into {target_sel or 'password input'}"
                            modified = True
                        elif bind_target_field == "username":
                            if "wait" in tool_name or "wait" in step.action.lower():
                                step.action = f"Wait for user to show {var_token}"
                            else:
                                step.action = f"Type into {target_sel or 'username input'}"
                            modified = True
                        elif bind_target_field == "url":
                            step.action = f"Navigate to {var_token}"
                            modified = True

                        # 若存在 old_val 则更新预期
                        if (
                            old_val
                            and isinstance(old_val, str)
                            and step.expected
                            and old_val in step.expected
                        ):
                            step.expected = step.expected.replace(old_val, var_token)
                            modified = True

                if modified:
                    affected_ids.append(c.id)

            audit_action = "test_case.bulk_batch_bind_variable"
            ws_event = "case.updated"
            extra_payload = {
                "targetField": bind_target_field,
                "variableKey": var_key,
            }
        else:
            raise TypeError(f"unsupported bulk action: {action!r}")

        # ------------------------------------------------------------------
        # 审计 + WS 载荷组装（每个受影响用例一行）
        # ------------------------------------------------------------------
        audits: list[BulkPerCaseAudit] = []
        for case_id in affected_ids:
            case = by_id.get(case_id)
            if case is None:
                # 防御性——仓储只会返回来自 ``ids`` 的 id。
                continue
            ws_payload: dict[str, object] = {
                "caseId": case.id,
                "publicId": case.public_id,
                "suiteId": case.suite_id,
                **extra_payload,
            }
            audit_row = AuditLog(
                id=new_id(),
                workspace_id=self._ctx.workspace_id,
                user_id=coerce_user_id(self._ctx.user_id),
                action=audit_action,
                resource_type="test_case",
                resource_id=case.id,
                metadata_json={"publicId": case.public_id, **extra_payload},
            )
            self._session.add(audit_row)
            audits.append(
                BulkPerCaseAudit(
                    audit_id=audit_row.id,
                    case_id=case.id,
                    public_id=case.public_id,
                    ws_event=ws_event,
                    ws_payload=ws_payload,
                )
            )
        # 刷新使审计行与任何延迟约束检查都在
        # 路由提交的同一事务内结算。这里的 flush
        # 是有意的，使审计侧的 IntegrityError（极不可能——
        # id 都是 CUID）在此处浮出，而不是在提交时。
        await self._session.flush()
        return BulkUpdateResult(affected_count=len(affected_ids), audits=audits)

    # ------------------------------------------------------------------
    # M1d-3 软删除 + 恢复
    # ------------------------------------------------------------------

    async def soft_delete(self, case_id: str) -> CaseLifecycleResult | None:
        """把活跃测试用例打上墓碑。

                行跨工作区、不存在**或**已删除时返回 ``None``（路由映射为 404）。
                「已删除」分支按 ``docs/API.md §3.3`` 也映射为 404
                （重复 DELETE 不是幂等的 204——该行对非 ``includeDeleted``
                查询已不可见，因此对它 DELETE 与「无此行」无法区分）。
        """
        case = await self._load_case_in_scope_including_deleted(case_id)
        if case is None:
            return None
        deleted_at = datetime.now(UTC)
        transitioned = await self._repo.mark_deleted(case.id, deleted_at=deleted_at)
        if not transitioned:
            # 已墓碑——对已软删除行 DELETE 返回 404，
            # 因为 LIST + GET 默认隐藏墓碑。
            return None
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="test_case.soft_deleted",
            resource_type="test_case",
            resource_id=case.id,
            metadata={
                "publicId": case.public_id,
                "deletedAt": deleted_at.isoformat(),
            },
        )
        return CaseLifecycleResult(
            ws_event="case.deleted",
            ws_payload={
                "caseId": case.id,
                "publicId": case.public_id,
                "suiteId": case.suite_id,
            },
            audit_action="test_case.soft_deleted",
            transitioned=True,
        )

    async def restore(self, case_id: str) -> CaseLifecycleResult | None:
        """复活一个已墓碑的测试用例。

                行跨工作区或从未存在时返回 ``None``（路由映射为 404）。
                恢复已活跃行是幂等的——它返回
                ``transitioned=False`` 的结果且不写审计行，因此
                路由仍应答 ``204 No Content``。
        """
        case = await self._load_case_in_scope_including_deleted(case_id)
        if case is None:
            return None
        restored_at = datetime.now(UTC)
        outcome = await self._repo.clear_deleted(case.id)
        if outcome is None:
            return None
        if not outcome:
            # 行存在且已活跃——幂等恢复，无审计行，
            # 无 WS 事件（什么都没变）。
            return CaseLifecycleResult(
                ws_event="case.restored",
                ws_payload={},
                audit_action="test_case.restored",
                transitioned=False,
            )
        await write_audit(
            self._session,
            workspace_id=self._ctx.workspace_id,
            user_id=self._ctx.user_id,
            action="test_case.restored",
            resource_type="test_case",
            resource_id=case.id,
            metadata={
                "publicId": case.public_id,
                "restoredAt": restored_at.isoformat(),
            },
        )
        return CaseLifecycleResult(
            ws_event="case.restored",
            ws_payload={
                "caseId": case.id,
                "publicId": case.public_id,
                "suiteId": case.suite_id,
            },
            audit_action="test_case.restored",
            transitioned=True,
        )


class StepReorderMismatchError(Exception):
    """``PATCH /test-cases/:id/steps/reorder`` 请求体与活跃步骤 id 不匹配。"""

    def __init__(
        self,
        *,
        duplicates: list[str],
        missing: list[str],
        unknown: list[str],
    ) -> None:
        super().__init__("reorder body must contain every step id exactly once")
        self.duplicates = duplicates
        self.missing = missing
        self.unknown = unknown


# 再导出校验器错误类型，使路由可以只从一个模块 ``except``
# ——为（本已很长的）路由文件保持窄导入面。
from divine_api.services.test_case_validator import (  # noqa: E402
    McpProviderNotRegisteredError,
)

__all__ = [
    "BulkLimitExceededError",
    "BulkPerCaseAudit",
    "BulkUpdateResult",
    "CaseLifecycleResult",
    "CaseWriteResult",
    "ConcurrentModificationError",
    "CrossWorkspaceIdsError",
    "InvalidBulkTargetSuiteError",
    "McpProviderNotRegisteredError",
    "StepReorderMismatchError",
    "TestCaseService",
]


# 未使用的 import 可避免当本模块是唯一拉入 :class:`CaseTag` 的
# 入口时 SQLAlchemy 抱怨导入环——对调用方并不需要显式再导出，
# 但它使 ORM 注册表在测试收集只导入本服务时
# 保持热态。
_ = CaseTag
