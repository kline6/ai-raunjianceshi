"""测试用例读取 + 写入端点（docs/API.md §3.3）——经测试集 -> 项目 -> 工作区 限定作用域。

每个 ``TestStepPublic.executable`` 由工作区 LLM 就绪状态打标。

写入接口面（M1d-2）覆盖 ``POST /test-cases``、``PATCH /test-cases/:id``、
``PATCH /test-cases/:id/steps``、``POST /test-cases/:id/steps``、
``PATCH /test-cases/:id/steps/reorder`` 与 ``POST /test-cases/:id/duplicate``。
所有写入端点按 ``docs/API.md §3.3`` 由 ``Role.QA / ADMIN / OWNER``
门禁——VIEWER 可读但绝不变更。并发控制使用 ``If-Unmodified-Since``
（409 ``CONCURRENT_MODIFICATION``）。按步骤的校验（``STEPS_REQUIRE_CODE_IN_ZERO_LLM``
+ ``MCP_PROVIDER_NOT_REGISTERED``）位于
:mod:`divine_api.services.test_case_validator`，并在此处经规范的
``{"error": {"code", "message", "details"}}`` 信封暴露。
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Annotated, Any

from arq.connections import ArqRedis
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from divine_core.capabilities import LlmStatus
from divine_db.models.case import TestStep
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.suites import SuiteRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_shared.domain.enums import (
    AutonomyLevel,
    CaseSource,
    CaseStatus,
    Priority,
    Role,
    TestingApproach,
)
from divine_shared.schemas.pagination import Page, PageMeta

from divine_api.auth.db import get_async_session
from divine_api.deps.api_key import require_api_key_or_role, tenant_via_api_key_or_session
from divine_api.deps.arq import get_arq
from divine_api.deps.run_dispatch import dispatch_run
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.deps.tier import require_autonomy, workspace_llm_status
from divine_api.routers._pagination import decode_cursor_or_400, encode_next
from divine_api.schemas.run import CaseArtifactPublic, CaseRunPublic
from divine_api.schemas.self_heal import (
    SelectorRepairApplied,
    SelectorRepairApplyRequest,
    SelectorRepairPublic,
    SelectorRepairRequest,
)
from divine_api.schemas.test_case import (
    AdHocRunResponse,
    BulkUpdateRequest,
    BulkUpdateResponse,
    StepAppend,
    StepReorderRequest,
    StepReplace,
    TestCaseCreate,
    TestCaseDetail,
    TestCaseListItem,
    TestCaseSearchHit,
    TestCaseUpdate,
    TestStepPublic,
)
from divine_api.services.run_service import RunService
from divine_api.services.self_heal_service import SelfHealError, SelfHealService
from divine_api.services.test_case_service import (
    BulkLimitExceededError,
    ConcurrentModificationError,
    CrossWorkspaceIdsError,
    InvalidBulkTargetSuiteError,
    McpProviderNotRegisteredError,
    StepReorderMismatchError,
    TestCaseService,
)
from divine_api.settings import get_settings
from divine_api.ws.publisher import publish_event

# ARQ 队列名与 :mod:`divine_api.routers.runs` 共用——必须与
# runner 的 ``WorkerSettings.queue_name`` 一致。这里就地书写（而不是导出
# 常量），以免 test-cases 路由反过来 import runs 路由。
_RUNS_QUEUE = "divine:runs"

router = APIRouter(prefix="/api/v1", tags=["test-cases"])

# 按 docs/API.md §3.3，每个变更端点共用的角色门禁。
_WRITER_ROLES: set[Role] = {Role.QA, Role.ADMIN, Role.OWNER}
_writer_dep = require_api_key_or_role(_WRITER_ROLES)

# 按 ``docs/API.md §3.3``，经 ``?includeDeleted=true`` 暴露墓碑行属于管理员
# 操作——QA 不能枚举软删除的用例。
_ADMIN_ROLES: set[Role] = {Role.ADMIN, Role.OWNER}


def _raise_self_heal(exc: SelfHealError) -> None:
    if exc.code == "STEP_NOT_FOUND":
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=exc.message) from exc
    if exc.code in {"SELF_HEAL_REQUIRES_ASSIST", "LLM_REQUIRED"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=exc.message) from exc
    raise HTTPException(status.HTTP_409_CONFLICT, detail=exc.message) from exc


def _require_admin_for_include_deleted(ctx: TenantContext, include_deleted: bool) -> None:
    """当非 ADMIN/OWNER 请求墓碑行时抛 403。

    写成普通函数（而不是依赖工厂），因为 ``include_deleted`` 是
    请求级查询参数——只有调用方主动要墓碑时才触发门禁，
    默认代码路径保持对 VIEWER 友好。
    """
    if include_deleted and ctx.role not in _ADMIN_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="includeDeleted requires ADMIN or OWNER",
        )


def _parse_if_unmodified_since(raw: str | None) -> datetime | None:
    """解析 ``If-Unmodified-Since`` HTTP 日期头。

    接受 RFC 7231 IMF-fixdate 规范形式
    （``Sun, 06 Nov 1994 08:49:37 GMT``）以及 ISO-8601（方便测试夹具 + JS
    客户端直接使用）。头缺失时返回 ``None``。格式非法
    抛 400，避免一个笔误悄悄退化成「后写者胜」。
    """
    if raw is None:
        return None
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        parsed = None
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="invalid If-Unmodified-Since header — expected HTTP-date or ISO-8601",
            ) from exc
    return parsed


def _step_executable(step: TestStep, llm_ready: bool) -> bool:
    """有代码的步骤可执行；只有动作的步骤需要工作区 LLM。"""
    if step.code:
        return True
    return llm_ready and bool(step.action)


def _step_public(step: TestStep, llm_ready: bool) -> TestStepPublic:
    return TestStepPublic(
        id=step.id,
        case_id=step.case_id,
        order=step.order,
        action=step.action,
        expected=step.expected,
        code=step.code,
        data=step.data,
        mcp_provider=step.mcp_provider,
        target_kind=step.target_kind,
        executable=_step_executable(step, llm_ready),
    )


async def _suite_in_scope(session: AsyncSession, suite_id: str, workspace_id: str) -> bool:
    suite = await SuiteRepo(session).get_by_id(suite_id)
    if suite is None:
        return False
    project = await ProjectRepo(session).get_by_id(suite.project_id)
    return project is not None and project.workspace_id == workspace_id


async def _resolve_case_internal_id(
    session: AsyncSession, workspace_id: str, case_id: str
) -> str | None:
    """把路径中的 id 映射为内部用例 id，作用域限定在 ``workspace_id``。

    详情页 + 前端编辑器以面向人的公开 id（``TC-1000``）寻址用例，
    而服务层经 ``get_by_id`` 按内部 id 做写入。此处先解析，使每个
    步骤/写入端点都同时接受两种形式（与 ``GET /test-cases/:id`` 一致）。
    没有匹配的作用域内有效用例时返回 ``None``——由调用方抛 404。
    """
    repo = TestCaseRepo(session)
    case = await repo.get_by_id(case_id)
    if case is None:
        case = await repo.get_by_public_id(case_id, workspace_id)
    if case is None or not await _suite_in_scope(session, case.suite_id, workspace_id):
        return None
    return case.id


def _build_service(session: AsyncSession, ctx: TenantContext) -> TestCaseService:
    """用会话 + 租户上下文组合出 :class:`TestCaseService`。"""
    return TestCaseService(
        ctx,
        TestCaseRepo(session),
        SuiteRepo(session),
        ProjectRepo(session),
    )


async def _refresh_steps_public(
    request: Request,
    session: AsyncSession,
    workspace_id: str,
    case_id: str,
) -> list[TestStepPublic]:
    """写入后重新加载并给每个步骤打上就绪状态标记。"""
    llm_ready = await workspace_llm_status(session, workspace_id) is LlmStatus.READY
    repo = TestCaseRepo(session)
    steps = await repo.get_steps(case_id)
    return [_step_public(s, llm_ready) for s in steps]


async def _detail_with_steps(
    request: Request,
    session: AsyncSession,
    workspace_id: str,
    case_id: str,
) -> TestCaseDetail:
    """构建从数据库重新加载的 :class:`TestCaseDetail` 载荷。

    供写入处理器在提交后使用，使响应与 ``GET /test-cases/:id``
    呈现同一套规范形状——线上只有单一响应模型可减少前端编辑器的
    schema 漂移面。
    """
    repo = TestCaseRepo(session)
    case = await repo.get_by_id(case_id)
    if case is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="case missing"
        )
    steps = await _refresh_steps_public(request, session, workspace_id, case.id)
    tags = await repo.get_tags(case.id)
    suite = await SuiteRepo(session).get_by_id(case.suite_id)
    effective_approach = (
        case.testing_approach
        or (suite.default_testing_approach if suite is not None else None)
        or TestingApproach.BLACK_BOX
    )
    return TestCaseDetail(
        id=case.id,
        suite_id=case.suite_id,
        public_id=case.public_id,
        name=case.name,
        title=case.title,
        slug=case.slug,
        description=case.description,
        preconditions=case.preconditions,
        source=case.source,
        status=case.status,
        priority=case.priority,
        owner_id=case.owner_id,
        testing_approach=case.testing_approach,
        effective_testing_approach=effective_approach,
        test_level=case.test_level,
        framework=case.framework,
        strategy_id=case.strategy_id,
        created_at=case.created_at,
        updated_at=case.updated_at,
        steps=steps,
        tags=tags,
        automation_file_path=case.automation_file_path,
        automation_code=case.automation_code,
        last_run_id=case.last_run_id,
        last_run_result=case.last_run_result,
        last_run_at=case.last_run_at,
        last_duration_ms=case.last_duration_ms,
        diff_threshold=case.diff_threshold,
        dataset_schema=case.dataset_schema,
        dataset_rows=case.dataset_rows,
    )


def _error_envelope(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    """按 docs/API.md §3 规定的规范 ``{"error": {...}}`` 载荷。"""
    return {"error": {"code": code, "message": message, "details": details}}


@router.get("/test-cases", response_model=Page[TestCaseListItem])
async def list_test_cases(
    suite_id: str | None = Query(default=None, alias="suiteId"),
    project_id: str | None = Query(default=None, alias="projectId"),
    status_: CaseStatus | None = Query(default=None, alias="status"),
    source: CaseSource | None = Query(default=None),
    priority: Priority | None = Query(default=None),
    testing_approach: TestingApproach | None = Query(default=None, alias="testingApproach"),
    tag: str | None = Query(default=None),
    q: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    include_deleted: bool = Query(default=False, alias="includeDeleted"),
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    session: AsyncSession = Depends(get_async_session),
) -> Page[TestCaseListItem]:
    """按测试集（过滤、分页）或按项目（全部测试集）列出用例。

    ``suiteId`` 或 ``projectId`` 必须且只能传一个。按测试集的路径套用
    完整的过滤/键集分页契约；按项目的路径返回该项目所有测试集下
    每个未删除用例（供 Cases 树把用例归组到其测试集之下使用）。目标
    跨工作区时两者都 404。

    ``?includeDeleted=true`` 暴露墓碑行。按 ``docs/API.md §3.3``
    该能力仅限 ADMIN/OWNER——QA + VIEWER 请求时得到 403。
    默认行为（不传查询参数 / 传 ``false``）隐藏每一个软删除行，
    使 VIEWER 的读取保持安全。
    """
    _require_admin_for_include_deleted(ctx, include_deleted)
    if (suite_id is None) == (project_id is None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="pass exactly one of suiteId or projectId",
        )

    # 按项目的路径——跨该项目所有测试集的扁平列表。
    if project_id is not None:
        project = await ProjectRepo(session).get_by_id(project_id)
        if project is None or project.workspace_id != ctx.workspace_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
        rows = await TestCaseRepo(session).list_by_project(project_id)
        suite_defaults = {
            suite.id: suite.default_testing_approach
            for suite in await SuiteRepo(session).list_by_project(project_id)
        }
        items = []
        for row in rows:
            item = TestCaseListItem.model_validate(row)
            item.effective_testing_approach = (
                row.testing_approach
                or suite_defaults.get(row.suite_id)
                or TestingApproach.BLACK_BOX
            )
            if testing_approach is None or item.effective_testing_approach == testing_approach:
                items.append(item)
        return Page[TestCaseListItem](
            items=items,
            meta=PageMeta(next_cursor=None, limit=len(items)),
        )

    # 按测试集的路径——带过滤 + 键集分页，
    assert suite_id is not None  # 并由上面的 XOR 守卫收窄。
    if not await _suite_in_scope(session, suite_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")
    decoded = decode_cursor_or_400(cursor)
    rows_page, next_keyset = await TestCaseRepo(session).list_by_suite_filtered(
        suite_id,
        status=status_,
        source=source,
        priority=priority,
        testing_approach=testing_approach,
        tag=tag,
        q=q,
        cursor=decoded,
        limit=limit,
        include_deleted=include_deleted,
    )
    suite = await SuiteRepo(session).get_by_id(suite_id)
    items = []
    for row in rows_page:
        item = TestCaseListItem.model_validate(row)
        item.effective_testing_approach = (
            row.testing_approach
            or (suite.default_testing_approach if suite is not None else None)
            or TestingApproach.BLACK_BOX
        )
        items.append(item)
    return Page[TestCaseListItem](
        items=items,
        meta=PageMeta(next_cursor=encode_next(next_keyset), limit=limit),
    )


@router.get("/test-cases/search", response_model=list[TestCaseSearchHit])
async def search_test_cases(
    q: str = Query(min_length=1, description="自然语言查询。"),
    limit: int = Query(default=10, ge=1, le=50),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> list[TestCaseSearchHit]:
    """工作区内的语义（或词法）测试用例搜索（M4-2）。

    使用已配置的本地 :class:`Embedder`（``DIVINE_EMBEDDINGS=fastembed``）
    按余弦相似度排序；嵌入被禁用时回退到词法打分，因此没有 LLM
    时词法搜索依然能返回结果。
    """
    from sqlalchemy import select
    from divine_core.embeddings import get_embedder
    from divine_db.models.case import TestCase
    from divine_db.models.project import Project, Suite

    from divine_api.services.semantic_search_service import (
        Candidate,
        SemanticSearchService,
    )

    rows = (
        await session.execute(
            select(TestCase.id, TestCase.name, TestCase.title, TestCase.description)
            .join(Suite, Suite.id == TestCase.suite_id)
            .join(Project, Project.id == Suite.project_id)
            .where(Project.workspace_id == ctx.workspace_id, TestCase.deleted_at.is_(None))
        )
    ).all()
    title_by_id = {r[0]: r[2] for r in rows}
    candidates = [
        # 在标题 + 名称 + 描述上排序，使人的说法与
        # 技术键名都能匹配查询。
        Candidate(case_id=r[0], name=r[1], text=f"{r[2]}\n{r[1]}\n{r[3] or ''}".strip())
        for r in rows
    ]
    service = SemanticSearchService(get_embedder())
    hits = service.rank(q, candidates, top_k=limit)
    return [
        TestCaseSearchHit(
            case_id=h.case_id,
            name=h.name,
            title=title_by_id.get(h.case_id, h.name),
            score=round(h.score, 4),
        )
        for h in hits
    ]


@router.get("/test-cases/{case_id}", response_model=TestCaseDetail)
async def get_test_case(
    case_id: str,
    request: Request,
    include_deleted: bool = Query(default=False, alias="includeDeleted"),
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    session: AsyncSession = Depends(get_async_session),
) -> TestCaseDetail:
    """返回用例及其有序步骤（含 executable）与标签；跨工作区时 404。

    墓碑行默认 404。ADMIN/OWNER 可经 ``?includeDeleted=true``
    暴露它们（与列表契约一致）。
    """
    _require_admin_for_include_deleted(ctx, include_deleted)
    repo = TestCaseRepo(session)
    case = (
        await repo.get_by_id_including_deleted(case_id)
        if include_deleted
        else await repo.get_by_id(case_id)
    )
    # 详情页以面向人的公开 id
    # （``TC-1000``）寻址用例，因此当路径段不是内部 id 时，
    # 回退到工作区作用域的公开 id 查询。``includeDeleted`` 保留内部 id
    # 路径（墓碑只能按内部 id 寻址）。
    if case is None and not include_deleted:
        case = await repo.get_by_public_id(case_id, ctx.workspace_id)
    if case is None or not await _suite_in_scope(session, case.suite_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    if not include_deleted and case.deleted_at is not None:
        # 防御性处理：``get_by_id`` 已经过滤墓碑，但保留
        # 显式检查能让契约在仓库变化时依然显而易见。
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    llm_ready = await workspace_llm_status(session, ctx.workspace_id) is LlmStatus.READY
    # 此处的 ``case_id`` 可能是公开 id（``TC-1102``），已在上面经
    # ``get_by_public_id`` 解析；步骤与标签是以**内部** id 为键的，因此
    # 要用 ``case.id`` 重新取键——直接使用原始路径段会
    # 让任何按公开 id 寻址的用例悄悄返回空列表。
    steps = await repo.get_steps(case.id)
    tags = await repo.get_tags(case.id)
    suite = await SuiteRepo(session).get_by_id(case.suite_id)
    effective_approach = (
        case.testing_approach
        or (suite.default_testing_approach if suite is not None else None)
        or TestingApproach.BLACK_BOX
    )
    last_run_id = case.last_run_id
    last_run_result = case.last_run_result
    last_run_at = case.last_run_at
    last_duration_ms = case.last_duration_ms

    if not last_run_id:
        from sqlalchemy import select
        from divine_db.models.run import Run, RunStep

        latest_run_stmt = (
            select(Run.id, Run.status, Run.completed_at, Run.duration_ms)
            .join(RunStep, RunStep.run_id == Run.id)
            .where(RunStep.case_id == case.id)
            .order_by(Run.created_at.desc())
            .limit(1)
        )
        latest_row = (await session.execute(latest_run_stmt)).first()
        if latest_row is not None:
            last_run_id = str(latest_row[0])
            status_obj = latest_row[1]
            last_run_result = (
                status_obj.value
                if hasattr(status_obj, "value")
                else str(status_obj)
                if status_obj is not None
                else None
            )
            last_run_at = latest_row[2]
            last_duration_ms = latest_row[3]

    return TestCaseDetail(
        id=case.id,
        suite_id=case.suite_id,
        public_id=case.public_id,
        name=case.name,
        title=case.title,
        slug=case.slug,
        description=case.description,
        preconditions=case.preconditions,
        source=case.source,
        status=case.status,
        priority=case.priority,
        owner_id=case.owner_id,
        testing_approach=case.testing_approach,
        effective_testing_approach=effective_approach,
        test_level=case.test_level,
        framework=case.framework,
        strategy_id=case.strategy_id,
        created_at=case.created_at,
        updated_at=case.updated_at,
        steps=[_step_public(s, llm_ready) for s in steps],
        tags=tags,
        automation_file_path=case.automation_file_path,
        automation_code=case.automation_code,
        last_run_id=last_run_id,
        last_run_result=last_run_result,
        last_run_at=last_run_at,
        last_duration_ms=last_duration_ms,
        diff_threshold=case.diff_threshold,
        dataset_schema=case.dataset_schema,
        dataset_rows=case.dataset_rows,
    )


@router.get("/test-cases/{case_id}/steps", response_model=list[TestStepPublic])
async def get_test_case_steps(
    case_id: str,
    request: Request,
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
    session: AsyncSession = Depends(get_async_session),
) -> list[TestStepPublic]:
    """只返回用例的步骤（步骤编辑器预加载）；跨工作区时 404。"""
    repo = TestCaseRepo(session)
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    llm_ready = await workspace_llm_status(session, ctx.workspace_id) is LlmStatus.READY
    steps: Sequence[TestStep] = await repo.get_steps(internal_id)
    return [_step_public(s, llm_ready) for s in steps]


# ---------------------------------------------------------------------------
# M1d-2 写入端点
# ---------------------------------------------------------------------------


def _raise_step_validation(exc: McpProviderNotRegisteredError) -> None:
    """把校验器异常翻译成规范信封 + 状态码。"""
    step_order = exc.step_index + 1
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=_error_envelope(
            "MCP_PROVIDER_NOT_REGISTERED",
            f"Step #{step_order}: MCP provider '{exc.name}' not registered.",
            {"name": exc.name, "stepIndex": exc.step_index, "stepOrder": step_order},
        ),
    )


def _raise_concurrent(exc: ConcurrentModificationError) -> None:
    """把并发失败翻译成规范的 409 信封。"""
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=_error_envelope(
            "CONCURRENT_MODIFICATION",
            "Test case was modified by another client.",
            {
                "resourceType": "test_case",
                "id": exc.public_id,
                "serverUpdatedAt": exc.server_updated_at.isoformat(),
            },
        ),
    )


def _raise_reorder_mismatch(exc: StepReorderMismatchError) -> None:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=_error_envelope(
            "INVALID_STEP_REORDER",
            "Reorder body must contain every existing step id exactly once.",
            {
                "duplicate": exc.duplicates,
                "missing": exc.missing,
                "unknown": exc.unknown,
            },
        ),
    )


@router.post(
    "/test-cases",
    response_model=TestCaseDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_test_case(
    body: TestCaseCreate,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> TestCaseDetail:
    """原子地创建测试用例 + 其步骤 + 其标签集合。"""
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.create(body)
    except McpProviderNotRegisteredError as exc:
        await session.rollback()
        _raise_step_validation(exc)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")
    await session.commit()
    detail = await _detail_with_steps(request, session, ctx.workspace_id, outcome.detail.id)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@router.patch("/test-cases/{case_id}", response_model=TestCaseDetail)
async def update_test_case(
    case_id: str,
    body: TestCaseUpdate,
    request: Request,
    if_unmodified_since: Annotated[str | None, Header(alias="If-Unmodified-Since")] = None,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> TestCaseDetail:
    """修补元数据 + 标签集合；遵循 ``If-Unmodified-Since``。"""
    parsed_ius = _parse_if_unmodified_since(if_unmodified_since)
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    case_id = internal_id
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.update(case_id, body, if_unmodified_since=parsed_ius)
    except ConcurrentModificationError as exc:
        await session.rollback()
        _raise_concurrent(exc)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    await session.commit()
    detail = await _detail_with_steps(request, session, ctx.workspace_id, outcome.detail.id)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@router.patch("/test-cases/{case_id}/steps", response_model=TestCaseDetail)
async def replace_test_case_steps(
    case_id: str,
    body: StepReplace,
    request: Request,
    if_unmodified_since: Annotated[str | None, Header(alias="If-Unmodified-Since")] = None,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> TestCaseDetail:
    """原子地全量替换步骤；遵循 ``If-Unmodified-Since``。"""
    parsed_ius = _parse_if_unmodified_since(if_unmodified_since)
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    case_id = internal_id
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.replace_steps(case_id, list(body.steps), if_unmodified_since=parsed_ius)
    except ConcurrentModificationError as exc:
        await session.rollback()
        _raise_concurrent(exc)
    except McpProviderNotRegisteredError as exc:
        await session.rollback()
        _raise_step_validation(exc)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    await session.commit()
    detail = await _detail_with_steps(request, session, ctx.workspace_id, outcome.detail.id)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@router.post(
    "/test-cases/{case_id}/steps",
    response_model=TestCaseDetail,
    status_code=status.HTTP_201_CREATED,
)
async def append_test_case_step(
    case_id: str,
    body: StepAppend,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> TestCaseDetail:
    """追加一个步骤，用行锁 ``SELECT MAX(order)`` 保证竞态安全。"""
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    case_id = internal_id
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.append_step(case_id, body)
    except McpProviderNotRegisteredError as exc:
        await session.rollback()
        _raise_step_validation(exc)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    await session.commit()
    detail = await _detail_with_steps(request, session, ctx.workspace_id, outcome.detail.id)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@router.patch("/test-cases/{case_id}/steps/reorder", response_model=TestCaseDetail)
async def reorder_test_case_steps(
    case_id: str,
    body: StepReorderRequest,
    request: Request,
    if_unmodified_since: Annotated[str | None, Header(alias="If-Unmodified-Since")] = None,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> TestCaseDetail:
    """原子地重排步骤。"""
    parsed_ius = _parse_if_unmodified_since(if_unmodified_since)
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    case_id = internal_id
    svc = _build_service(session, ctx)
    try:
        outcome_pair = await svc.reorder_steps(
            case_id,
            list(body.step_ids_in_order),
            if_unmodified_since=parsed_ius,
        )
    except ConcurrentModificationError as exc:
        await session.rollback()
        _raise_concurrent(exc)
    except StepReorderMismatchError as exc:
        await session.rollback()
        _raise_reorder_mismatch(exc)
    if outcome_pair is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    outcome, _ = outcome_pair
    await session.commit()
    detail = await _detail_with_steps(request, session, ctx.workspace_id, outcome.detail.id)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


@router.post(
    "/test-cases/{case_id}/self-heal/propose",
    response_model=SelectorRepairPublic,
    dependencies=[Depends(require_autonomy(AutonomyLevel.ASSIST))],
)
async def propose_selector_repair(
    case_id: str,
    body: SelectorRepairRequest,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> SelectorRepairPublic:
    """提出一个已校验的、仅含选择器的补丁；绝不改动测试步骤。"""
    service = SelfHealService(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
    )
    try:
        proposal = await service.propose(
            case_id,
            step_id=body.step_id,
            error=body.error,
            dom_snapshot=body.dom_snapshot,
        )
    except SelfHealError as exc:
        await session.rollback()
        _raise_self_heal(exc)
    await session.commit()
    return proposal


@router.post(
    "/test-cases/{case_id}/self-heal/apply",
    response_model=SelectorRepairApplied,
    dependencies=[Depends(require_autonomy(AutonomyLevel.ASSIST))],
)
async def apply_selector_repair(
    case_id: str,
    body: SelectorRepairApplyRequest,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> SelectorRepairApplied:
    """在自主度检查 + 代码过期检查之后应用经人工批准的提案。"""
    service = SelfHealService(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
    )
    try:
        applied = await service.apply(case_id, body)
    except SelfHealError as exc:
        await session.rollback()
        _raise_self_heal(exc)
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event="case.steps.replaced",
        data={"caseId": case_id, "stepId": applied.step_id, "selfHealed": True},
    )
    return applied


@router.post(
    "/test-cases/{case_id}/run",
    response_model=AdHocRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_test_case_now(
    case_id: str,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
    arq: ArqRedis = Depends(get_arq),
) -> AdHocRunResponse:
    """临时捷径：先校验，再委托给 M1c 的 ``RunService.create_run``。

    预检在委托给执行服务之前校验所选用例。LLM 就绪状态
    由共享的执行门禁强制。校验失败经与 ``POST /test-cases``
    相同的规范信封暴露，使前端编辑器的错误渲染不必分叉。预检失败时
    不会创建任何 ``runs`` 行——校验器在我们进入 ``RunService.create_run`` 之前
    就抛错。

    成功时返回 202 及 ``runId`` / ``publicId`` / ``statusUrl`` /
    ``wsRoom``，使前端能立即深链到 ``/runs/<publicId>`` 并
    订阅实时的 ``run:<id>`` 频道。
    """
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    case_id = internal_id
    svc = _build_service(session, ctx)
    try:
        run = await svc.trigger_adhoc_run(case_id)
    except McpProviderNotRegisteredError as exc:
        await session.rollback()
        _raise_step_validation(exc)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")

    # 与 POST /runs 相同的分发接缝：本地模式没有 ARQ 消费者
    # （由 supervisor 从数据库里取走 QUEUED 行），所以在这里入队既
    # 会在没有 broker 时失败，又会在有 broker 时冒重复执行的风险。
    job_id = await dispatch_run(
        mode=get_settings().mode, arq=arq, run_id=run.id, queue_name=_RUNS_QUEUE
    )
    if job_id is not None:
        run_service = RunService(ctx, RunRepo(session), ProjectRepo(session))
        await run_service.attach_arq_job_id(run.id, job_id)
    await session.commit()
    await session.refresh(run)
    return AdHocRunResponse(
        run_id=run.id,
        public_id=run.public_id,
        status_url=f"/runs/{run.public_id}",
        ws_room=f"run:{run.id}",
    )


@router.post(
    "/test-cases/{case_id}/duplicate",
    response_model=TestCaseDetail,
    status_code=status.HTTP_201_CREATED,
)
async def duplicate_test_case(
    case_id: str,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> TestCaseDetail:
    """在同一测试集内克隆用例 + 其步骤 + 标签（生成新的公开 id）。"""
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    case_id = internal_id
    svc = _build_service(session, ctx)
    outcome = await svc.duplicate(case_id)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    await session.commit()
    detail = await _detail_with_steps(request, session, ctx.workspace_id, outcome.detail.id)
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )
    return detail


# ---------------------------------------------------------------------------
# M1d-3 软删除 + 恢复
# ---------------------------------------------------------------------------


@router.delete(
    "/test-cases/{case_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_test_case(
    case_id: str,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """软删除一个测试用例（置 ``deleted_at=NOW()``）。

    从生效转为已删除时返回 204。行跨工作区、从未存在、
    或已是墓碑时返回 404——重复 DELETE 与「没有这一行」
    无法区分，因为默认的列表 / 详情查询会隐藏墓碑（按 ``docs/API.md §3.3``）。
    """
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    case_id = internal_id
    svc = _build_service(session, ctx)
    outcome = await svc.soft_delete(case_id)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    await session.commit()
    await publish_event(
        request,
        topic=f"workspace:{ctx.workspace_id}",
        event=outcome.ws_event,
        data=outcome.ws_payload,
    )


# ---------------------------------------------------------------------------
# M1d-7 批量更新
# ---------------------------------------------------------------------------


def _raise_bulk_limit(exc: BulkLimitExceededError) -> None:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=_error_envelope(
            "BULK_LIMIT_EXCEEDED",
            f"bulk-update accepts at most {exc.limit} ids per request.",
            {"received": exc.received, "limit": exc.limit},
        ),
    )


def _raise_cross_workspace_ids(exc: CrossWorkspaceIdsError) -> None:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=_error_envelope(
            "CROSS_WORKSPACE_IDS",
            "One or more ids do not belong to the caller's workspace.",
            {"offendingIds": exc.offending_ids},
        ),
    )


def _raise_invalid_target_suite(exc: InvalidBulkTargetSuiteError) -> None:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=_error_envelope(
            "INVALID_TARGET_SUITE",
            "Target suite is not in the caller's workspace (or does not exist).",
            {"suiteId": exc.suite_id},
        ),
    )


@router.post(
    "/test-cases/bulk-update",
    response_model=BulkUpdateResponse,
    status_code=status.HTTP_200_OK,
)
async def bulk_update_test_cases(
    body: BulkUpdateRequest,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> BulkUpdateResponse:
    """对 ≤100 个用例应用 ``action``（delete / move / priority / tag-add / tag-remove）。

    单事务（不做部分应用）。Pydantic 判别器已把 ``body``
    收窄为某个变体；服务在变更前校验 100 个 id 的上限、
    跨工作区约束与移动目标。成功时返回 ``{updated, auditIds}``，并在
    提交**之后**为每个受影响的用例发一条 WS 事件，使订阅方绝不会观察到幻影事件。
    """
    svc = _build_service(session, ctx)
    try:
        outcome = await svc.bulk_update(body)
    except BulkLimitExceededError as exc:
        await session.rollback()
        _raise_bulk_limit(exc)
    except CrossWorkspaceIdsError as exc:
        await session.rollback()
        _raise_cross_workspace_ids(exc)
    except InvalidBulkTargetSuiteError as exc:
        await session.rollback()
        _raise_invalid_target_suite(exc)
    await session.commit()
    for audit in outcome.audits:
        await publish_event(
            request,
            topic=f"workspace:{ctx.workspace_id}",
            event=audit.ws_event,
            data=audit.ws_payload,
        )
    return BulkUpdateResponse(
        updated=outcome.affected_count,
        audit_ids=[a.audit_id for a in outcome.audits],
    )


@router.post(
    "/test-cases/{case_id}/restore",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def restore_test_case(
    case_id: str,
    request: Request,
    ctx: TenantContext = Depends(_writer_dep),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """恢复一个软删除的测试用例（清除 ``deleted_at``）。

    按 ``docs/API.md §3.3`` 幂等：恢复后再次 POST 返回 204。
    行跨工作区或从未存在时返回 404。
    """
    svc = _build_service(session, ctx)
    outcome = await svc.restore(case_id)
    if outcome is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")
    await session.commit()
    if outcome.transitioned:
        await publish_event(
            request,
            topic=f"workspace:{ctx.workspace_id}",
            event=outcome.ws_event,
            data=outcome.ws_payload,
        )


# ---------------------------------------------------------------------------
# M2-12 —— 代码导出
# ---------------------------------------------------------------------------

_EXPORT_TARGETS: frozenset[str] = frozenset({"playwright", "cypress", "selenium"})


@router.get(
    "/test-cases/{case_id}/export",
    response_class=Response,
    summary="Export test case as runnable code (docs/API.md §3.18)",
)
async def export_test_case_code(
    case_id: str,
    target: str = Query(default="playwright"),
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """把测试用例步骤作为可运行脚本返回（M2-12）。

    遍历 ``step.code``，把每个步骤包进目标框架的脚手架里。
    没有 ``code`` 的步骤渲染为 TODO 注释——在 ZERO 层级、无 LLM 时始终
    成功。写入一条 ``code_exports`` 行以供审计追溯。

    支持的 ``target`` 值：``playwright``（默认）、``cypress``、
    ``selenium``。未知值返回 400 ``INVALID_EXPORT_TARGET``。
    """
    if target not in _EXPORT_TARGETS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_error_envelope(
                "INVALID_EXPORT_TARGET",
                f"Unsupported target {target!r}. Choose: playwright, cypress, selenium.",
                {"target": target, "supported": sorted(_EXPORT_TARGETS)},
            ),
        )

    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")

    repo = TestCaseRepo(session)
    case = await repo.get_by_id(internal_id)
    if (
        case is None
        or case.deleted_at is not None
        or not await _suite_in_scope(session, case.suite_id, ctx.workspace_id)
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")

    steps: list[Any] = list(await repo.get_steps(internal_id))

    from divine_api.services.code_export_service import export_filename, generate_export

    export_row = generate_export(
        case,
        steps,
        target,
        user_id=uuid.UUID(ctx.user_id),
    )
    session.add(export_row)
    await session.commit()

    filename = export_filename(case, target)
    return Response(
        content=export_row.exported_code_text,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/test-cases/{case_id}/artifacts",
    response_model=list[CaseArtifactPublic],
)
async def list_case_artifacts(
    case_id: str,
    ctx: Annotated[TenantContext, Depends(require_workspace_membership)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    limit: int = Query(default=100, ge=1, le=500),
) -> list[CaseArtifactPublic]:
    """返回执行过该测试用例的所有测试执行所产生的历史产物。"""
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")

    repo = TestCaseRepo(session)
    case = await repo.get_by_id(internal_id)
    if (
        case is None
        or case.deleted_at is not None
        or not await _suite_in_scope(session, case.suite_id, ctx.workspace_id)
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")

    from sqlalchemy import func, select
    from divine_db.models.case import TestStep
    from divine_db.models.run import Artifact, Run, RunStep

    stmt = (
        select(
            Artifact,
            Run.id.label("run_id"),
            Run.public_id.label("run_public_id"),
            Run.status.label("run_status"),
            Run.created_at.label("run_date"),
            func.dense_rank()
            .over(partition_by=RunStep.run_id, order_by=RunStep.step_order.asc())
            .label("case_step_order"),
            RunStep.state_snapshot.label("state_snapshot"),
        )
        .join(RunStep, RunStep.id == Artifact.run_step_id)
        .join(Run, Run.id == RunStep.run_id)
        .where(RunStep.case_id == internal_id)
        .order_by(Run.created_at.desc(), RunStep.step_order.asc(), Artifact.created_at.asc())
        .limit(limit)
    )
    rows = list((await session.execute(stmt)).all())

    def _artifact_sort_key(row: Any) -> tuple[float, int, int, Any]:
        artifact = row[0]
        run_date: datetime = row[4]
        case_step_order: int = int(row[5])
        m = artifact.metadata_json or {}
        p = m.get("phase")
        phase_rank = 0 if p == "before" else (1 if p == "after" else 2)
        ts = run_date.timestamp() if run_date else 0.0
        return (-ts, case_step_order, phase_rank, artifact.created_at)

    rows.sort(key=_artifact_sort_key)

    tc_steps_stmt = select(TestStep.order, TestStep.action).where(TestStep.case_id == internal_id)
    tc_steps_map: dict[int, str] = {
        int(r[0]): str(r[1]) for r in (await session.execute(tc_steps_stmt)).all()
    }

    return [
        CaseArtifactPublic(
            id=artifact.id,
            run_id=run_id,
            run_public_id=run_public_id,
            run_status=run_status,
            run_date=run_date,
            run_step_id=artifact.run_step_id,
            step_order=int(case_step_order),
            step_title=(
                str(
                    (snap := state_snapshot if isinstance(state_snapshot, dict) else {}).get(
                        "action"
                    )
                    or snap.get("description")
                    or snap.get("title")
                    or ""
                ).strip()
                or tc_steps_map.get(int(case_step_order))
                or None
            ),
            kind=artifact.kind,
            size_bytes=artifact.size_bytes,
            mime_type=artifact.mime_type,
            created_at=artifact.created_at,
            metadata=artifact.metadata_json,
        )
        for (
            artifact,
            run_id,
            run_public_id,
            run_status,
            run_date,
            case_step_order,
            state_snapshot,
        ) in rows
    ]


@router.get(
    "/test-cases/{case_id}/runs",
    response_model=list[CaseRunPublic],
    summary="List historical runs for a test case",
)
async def list_case_runs(
    case_id: str,
    ctx: Annotated[TenantContext, Depends(require_workspace_membership)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
    limit: int = Query(default=50, ge=1, le=200),
) -> list[CaseRunPublic]:
    """返回执行过该测试用例的历史执行记录。"""
    internal_id = await _resolve_case_internal_id(session, ctx.workspace_id, case_id)
    if internal_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")

    repo = TestCaseRepo(session)
    case = await repo.get_by_id(internal_id)
    if (
        case is None
        or case.deleted_at is not None
        or not await _suite_in_scope(session, case.suite_id, ctx.workspace_id)
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="test case not found")

    from sqlalchemy import select
    from divine_db.models.run import Run, RunStep

    from divine_api.schemas.run import PlaywrightConfig

    stmt = (
        select(
            Run.id,
            Run.public_id,
            Run.status,
            Run.created_at,
            Run.started_at,
            Run.completed_at,
            Run.metadata_json.label("run_metadata"),
        )
        .outerjoin(RunStep, RunStep.run_id == Run.id)
        .where((RunStep.case_id == internal_id) | (Run.id == case.last_run_id))
        .group_by(Run.id)
        .order_by(Run.created_at.desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()

    items: list[CaseRunPublic] = []
    for r in rows:
        metadata_dict = r.run_metadata if isinstance(r.run_metadata, dict) else {}
        pw_cfg: PlaywrightConfig | None = None
        if "playwright_config" in metadata_dict and isinstance(
            metadata_dict["playwright_config"], dict
        ):
            try:
                pw_cfg = PlaywrightConfig.model_validate(metadata_dict["playwright_config"])
            except Exception:
                pw_cfg = None

        items.append(
            CaseRunPublic(
                id=r.id,
                public_id=r.public_id,
                status=r.status,
                created_at=r.created_at,
                started_at=r.started_at,
                completed_at=r.completed_at,
                playwright_config=pw_cfg,
            )
        )
    return items
