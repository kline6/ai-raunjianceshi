"""Agent 对话面板的工具执行器（M3-12 扩展）。

聊天面板的模型可通过回复 ``{"tool": "<name>", "arguments": {...}}``
请求工具。本模块提供 CONVERSATION 面板可调用的工具注册表，
并接到真实服务：

只读（自动执行）：
    ``case.get``          —— 用例元数据 + 步骤，按公开 id 寻址。
    ``cases.search``      —— 按公开 id 或标题子串查找用例。
    ``project.overview``  —— 项目及其测试集 / 用例数与最近执行。
    ``suites.list``       —— 某项目的测试集及用例数。
    ``suite.get``         —— 单个测试集及其用例。
    ``runs.list``         —— 某项目的近期执行。
    ``run.get``           —— 单次执行的状态与步骤计数。

变更类（以确认卡呈现给用户；只有在显式确认往返携带
``execute: true`` 后才执行）：
    ``case.update_meta``  —— 标题 / 描述 / 优先级。
    ``case.set_steps``    —— 整体有序替换该用例的步骤。
    ``run.trigger``       —— 执行某测试集的全部活跃用例。

变更复用 :class:`TestCaseService` / :class:`RunService`，因此租户
作用域、角色检查、LLM 就绪状态、校验与审计日志都
原样生效。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.suites import SuiteRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_shared.domain.enums import Priority, RunTrigger

if TYPE_CHECKING:
    from arq.connections import ArqRedis
    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_db.models.project import Project
    from divine_db.models.run import Run

    from divine_api.deps.scope import TenantContext
    from divine_api.services.test_case_service import TestCaseService


class ToolDeniedError(Exception):
    """在没有先前用户确认的情况下调用变更类工具时抛出。"""


class ToolInputError(Exception):
    """工具参数校验失败时抛出；消息面向模型。"""


class CaseGetArgs(BaseModel):
    case_id: str = Field(min_length=1, description="测试用例的公开 ID，如 TC-1100")


class CasesSearchArgs(BaseModel):
    query: str = Field(min_length=1, description="公开 ID 或标题子串")


class ProjectOverviewArgs(BaseModel):
    project: str | None = Field(
        default=None, description="项目名称、slug 或 ID；省略表示所有项目"
    )


class ProjectArgs(BaseModel):
    project: str = Field(min_length=1, description="项目名称、slug 或 ID")


class SuitesListArgs(ProjectArgs):
    query: str | None = Field(default=None, description="测试集名称子串")


class SuiteGetArgs(BaseModel):
    suite_id: str = Field(min_length=1)


class RunsListArgs(ProjectArgs):
    limit: int = Field(default=10, ge=1, le=25)


class RunGetArgs(BaseModel):
    run_id: str = Field(min_length=1, description="执行的公开 ID，如 R-1001")


class RunTriggerArgs(BaseModel):
    suite_id: str = Field(min_length=1)
    env: str = Field(default="staging", min_length=1, max_length=32)


class CaseUpdateMetaArgs(BaseModel):
    case_id: str = Field(min_length=1)
    title: str | None = None
    description: str | None = None
    priority: Priority | None = None


class StepDraft(BaseModel):
    """代理想写入的一个步骤。``action`` 可为空（一份由
        用户填写的草稿），与 ``StepAppend`` 一致。
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", populate_by_name=True)

    action: str = ""
    expected: str = ""
    code: str | None = None
    mcp_provider: str = Field(default="playwright-mcp", alias="mcpProvider")
    target_kind: str = Field(default="FE_WEB", alias="targetKind")
    order: int | None = Field(default=None, ge=0)


class CaseSetStepsArgs(BaseModel):
    case_id: str = Field(min_length=1)
    steps: list[StepDraft] = Field(min_length=1, max_length=100)


READ_TOOLS: dict[str, type[BaseModel]] = {
    "case.get": CaseGetArgs,
    "cases.search": CasesSearchArgs,
    "project.overview": ProjectOverviewArgs,
    "suites.list": SuitesListArgs,
    "suite.get": SuiteGetArgs,
    "runs.list": RunsListArgs,
    "run.get": RunGetArgs,
}
WRITE_TOOLS: dict[str, type[BaseModel]] = {
    "case.update_meta": CaseUpdateMetaArgs,
    "case.set_steps": CaseSetStepsArgs,
    "run.trigger": RunTriggerArgs,
}

# 注入系统提示词的紧凑描述，使模型知道
# 它能请求什么、以什么形状请求。
TOOLS_PROMPT = """
## Tools

Reply with prose, or with a single JSON object (and nothing else) to call a tool:
{"tool": "<name>", "arguments": {...}}

Read-only tools (executed immediately, result returned to you):
- case.get {"case_id": "TC-1100"} - case metadata + ordered steps.
- cases.search {"query": "login"} - match on public id or title.
- project.overview {"project"?: "omni"} - projects with suite/case counts and
  the last run; omit "project" to list every project.
- suites.list {"project": "omni", "query"?: "smoke"} - suites with case counts.
- suite.get {"suite_id": "<id from suites.list>"} - suite and its cases.
- runs.list {"project": "omni", "limit"?: 10} - most recent runs.
- run.get {"run_id": "R-1001"} - run status and step counters.

Mutating tools (the user sees a confirm card; your JSON alone does nothing):
- case.update_meta {"case_id": "TC-1100", "title"?: str, "description"?: str,
  "priority"?: "P0"|"P1"|"P2"|"P3"}
- case.set_steps {"case_id": "TC-1100", "steps": [{"action": str, "expected": str,
  "code"?: str|null, "mcpProvider"?: str, "targetKind"?: str, "order"?: int}, ...]}
- run.trigger {"suite_id": "<id from suites.list>", "env"?: "staging"} - run every
  active case in the suite; check progress later with run.get.

For step edits: call case.get first, then propose case.set_steps with the FULL
new step list (it replaces atomically). Keep every step's action non-empty.
"""


def _case_brief(detail: Any) -> dict[str, object]:
    """TestCaseDetailOut 类对象的紧凑、面向模型的投影。"""
    return {
        "public_id": detail.public_id,
        "title": detail.title,
        "description": detail.description,
        "priority": detail.priority,
        "status": detail.status,
        "steps": [
            {"order": s.order, "action": s.action, "expected": s.expected}
            for s in (detail.steps or [])
        ],
    }


async def execute_tool(
    tool: str,
    args: dict[str, object],
    *,
    session: AsyncSession,
    ctx: TenantContext,
    case_service: TestCaseService,
    confirmed: bool = False,
    arq: ArqRedis | None = None,
) -> dict[str, object]:
    """执行一个代理工具请求。

        只读工具立即运行。变更类工具在 ``confirmed`` 不为 true 时抛
        :class:`ToolDeniedError`——调用方（SSE/WS 层）负责
        呈现确认卡并带用户决定重新调用。
    """
    spec = READ_TOOLS.get(tool) or WRITE_TOOLS.get(tool)
    if spec is None:
        raise ToolInputError(f"unknown tool: {tool}")
    try:
        parsed: Any = spec.model_validate(args)
    except ValidationError as exc:
        raise ToolInputError(exc.json(indent=None)) from exc

    if tool in READ_TOOLS:
        return await _READ_HANDLERS[tool](parsed, session=session, ctx=ctx)
    if not confirmed:
        raise ToolDeniedError(tool)
    if tool == "run.trigger":
        return await _run_trigger(parsed, session=session, ctx=ctx, arq=arq)
    if tool == "case.update_meta":
        return await _case_update_meta(parsed, session=session, ctx=ctx, case_service=case_service)
    if tool == "case.set_steps":
        return await _case_set_steps(parsed, session=session, ctx=ctx, case_service=case_service)
    raise ToolInputError(f"unhandled tool: {tool}")


# ---------------------------------------------------------------------------
# 只读工具
# ---------------------------------------------------------------------------


async def _resolve_case(session: AsyncSession, ctx: TenantContext, case_id: str) -> tuple[Any, Any]:
    """把公开或内部用例 id 解析为 (row, detail)，否则抛错。"""
    repo = TestCaseRepo(session)
    row = await repo.get_by_id(case_id) or await repo.get_by_public_id(case_id, ctx.workspace_id)
    if row is None:
        raise ToolInputError(f"case not found: {case_id}")
    suite = await SuiteRepo(session).get_by_id(row.suite_id)
    if suite is None:
        raise ToolInputError(f"case not found: {case_id}")
    project = await ProjectRepo(session).get_by_id(suite.project_id)
    if project is None or project.workspace_id != ctx.workspace_id:
        raise ToolInputError(f"case not found: {case_id}")
    return row, suite


async def _case_get(
    args: CaseGetArgs, *, session: AsyncSession, ctx: TenantContext
) -> dict[str, object]:
    row, _suite = await _resolve_case(session, ctx, args.case_id)
    steps = await TestCaseRepo(session).get_steps(row.id)
    # 在触碰惰性 ORM 属性**之前**把行投影为普通字典——
    # `row.steps` 会在 greenlet 上下文之外惰性加载并崩溃。
    brief: dict[str, object] = {
        "public_id": row.public_id,
        "title": row.title,
        "description": row.description,
        "priority": row.priority,
        "status": row.status,
        "steps": [{"order": s.order, "action": s.action, "expected": s.expected} for s in steps],
    }
    return {"found": True, "case": brief}


async def _cases_search(
    args: CasesSearchArgs, *, session: AsyncSession, ctx: TenantContext
) -> dict[str, object]:
    q = args.query.strip().lower()
    rows = await TestCaseRepo(session).list_by_workspace(ctx.workspace_id)
    items = [
        {"public_id": row.public_id, "title": row.title}
        for row in rows
        if q in row.public_id.lower() or q in (row.title or "").lower()
    ]
    return {"items": items[:25]}


def _run_brief(run: Run) -> dict[str, object]:
    return {
        "public_id": run.public_id,
        "name": run.name,
        "status": run.status,
        "env": run.env,
        "trigger": run.trigger,
        "created_at": run.created_at,
        "completed_at": run.completed_at,
        "total_steps": run.total_steps,
        "passed_steps": run.passed_steps,
        "failed_steps": run.failed_steps,
    }


async def _resolve_project(session: AsyncSession, ctx: TenantContext, ref: str) -> Project:
    """在工作区内按 id、slug 或名称（不区分大小写）匹配项目。"""
    project = await ProjectRepo(session).resolve_ref(ctx.workspace_id, ref)
    if project is None:
        raise ToolInputError(f"project not found: {ref}")
    return project


async def _project_overview(
    args: ProjectOverviewArgs, *, session: AsyncSession, ctx: TenantContext
) -> dict[str, object]:
    repo = ProjectRepo(session)
    projects = (
        [await _resolve_project(session, ctx, args.project)]
        if args.project
        else list(await repo.list_by_workspace(ctx.workspace_id))
    )
    ids = [p.id for p in projects]
    counts = await repo.active_counts(ids)
    latest = await RunRepo(session).latest_by_projects(ids)
    items: list[dict[str, object]] = []
    for project in projects:
        suite_count, case_count = counts.get(project.id, (0, 0))
        last_run = latest.get(project.id)
        items.append(
            {
                "id": project.id,
                "slug": project.slug,
                "name": project.name,
                "suite_count": suite_count,
                "case_count": case_count,
                "last_run": _run_brief(last_run) if last_run else None,
            }
        )
    return {"projects": items}


async def _suites_list(
    args: SuitesListArgs, *, session: AsyncSession, ctx: TenantContext
) -> dict[str, object]:
    project = await _resolve_project(session, ctx, args.project)
    repo = SuiteRepo(session)
    suites = list(await repo.list_by_project(project.id))
    if args.query:
        q = args.query.strip().lower()
        suites = [s for s in suites if q in s.name.lower()]
    page = suites[:50]
    counts = await repo.case_counts([s.id for s in page])
    return {
        "project": project.name,
        "total": len(suites),
        "suites": [{"id": s.id, "name": s.name, "case_count": counts.get(s.id, 0)} for s in page],
    }


async def _suite_get(
    args: SuiteGetArgs, *, session: AsyncSession, ctx: TenantContext
) -> dict[str, object]:
    suite = await SuiteRepo(session).get_active_by_id(args.suite_id)
    project = await ProjectRepo(session).get_active_by_id(suite.project_id) if suite else None
    if suite is None or project is None or project.workspace_id != ctx.workspace_id:
        raise ToolInputError(f"suite not found: {args.suite_id}")
    cases, _ = await TestCaseRepo(session).list_by_suite_filtered(suite.id, limit=100)
    return {
        "suite": {
            "id": suite.id,
            "name": suite.name,
            "description": suite.description,
            "project": project.name,
        },
        "cases": [
            {"public_id": c.public_id, "title": c.title, "priority": c.priority, "status": c.status}
            for c in cases
        ],
    }


async def _runs_list(
    args: RunsListArgs, *, session: AsyncSession, ctx: TenantContext
) -> dict[str, object]:
    project = await _resolve_project(session, ctx, args.project)
    runs, _ = await RunRepo(session).list_by_project(project.id, limit=args.limit)
    return {"project": project.name, "runs": [_run_brief(r) for r in runs]}


async def _run_get(
    args: RunGetArgs, *, session: AsyncSession, ctx: TenantContext
) -> dict[str, object]:
    repo = RunRepo(session)
    run_id = await repo.resolve_id(args.run_id, ctx.workspace_id)
    found = await repo.get_with_summary(run_id) if run_id else None
    if found is None or found[0].workspace_id != ctx.workspace_id:
        raise ToolInputError(f"run not found: {args.run_id}")
    run, summary = found
    # 实时计数：Run 上的列只有在执行完成后才是最终值。
    return {
        "run": {
            **_run_brief(run),
            "total_steps": summary.total_steps,
            "passed_steps": summary.passed_steps,
            "failed_steps": summary.failed_steps,
        }
    }


_READ_HANDLERS: dict[str, Callable[..., Awaitable[dict[str, object]]]] = {
    "case.get": _case_get,
    "cases.search": _cases_search,
    "project.overview": _project_overview,
    "suites.list": _suites_list,
    "suite.get": _suite_get,
    "runs.list": _runs_list,
    "run.get": _run_get,
}


# ---------------------------------------------------------------------------
# 变更类工具
# ---------------------------------------------------------------------------


async def _case_update_meta(
    args: CaseUpdateMetaArgs,
    *,
    session: AsyncSession,
    ctx: TenantContext,
    case_service: TestCaseService,
) -> dict[str, object]:
    from divine_api.schemas.test_case import TestCaseUpdate

    row, _suite = await _resolve_case(session, ctx, args.case_id)
    # 只取调用方实际发送的键——用全部字段构建 TestCaseUpdate
    # 会把省略的字段标记为显式设置，并在部分编辑时清空
    # NOT-NULL 列（title/priority）。
    body = TestCaseUpdate.model_validate(args.model_dump(exclude={"case_id"}, exclude_unset=True))
    outcome = await case_service.update(row.id, body, if_unmodified_since=None)
    if outcome is None:
        raise ToolInputError(f"case not found: {args.case_id}")
    return {"ok": True, "public_id": outcome.detail.public_id}


async def _case_set_steps(
    args: CaseSetStepsArgs,
    *,
    session: AsyncSession,
    ctx: TenantContext,
    case_service: TestCaseService,
) -> dict[str, object]:
    from divine_api.schemas.test_case import StepAppend

    # replace_steps 以**内部** id 为键——先解析公开 id。
    row, _suite = await _resolve_case(session, ctx, args.case_id)
    steps = [StepAppend.model_validate(s.model_dump(by_alias=True)) for s in args.steps]
    outcome = await case_service.replace_steps(row.id, steps, if_unmodified_since=None)
    if outcome is None:
        raise ToolInputError(f"case not found: {args.case_id}")
    return {"ok": True, "public_id": outcome.detail.public_id, "step_count": len(steps)}


async def _run_trigger(
    args: RunTriggerArgs,
    *,
    session: AsyncSession,
    ctx: TenantContext,
    arq: ArqRedis | None,
) -> dict[str, object]:
    from fastapi import HTTPException

    from divine_api.deps.run_dispatch import dispatch_run
    from divine_api.services.run_service import RunService
    from divine_api.settings import get_settings

    svc = RunService(ctx, RunRepo(session), ProjectRepo(session))
    try:
        # 保存点：若分派失败，执行行及其审计条目会一起回滚，
        # 而不是带着工具错误备注被提交成一条孤儿 QUEUED 执行。
        async with session.begin_nested():
            run = await svc.create_run_for_suite(
                suite_id=args.suite_id,
                name=None,
                branch=None,
                commit_sha=None,
                env=args.env,
                trigger=RunTrigger.AGENT,
                user_id=ctx.user_id,
                mcp_routing_override=None,
            )
            job_id = await dispatch_run(
                mode=get_settings().mode, arq=arq, run_id=run.id, queue_name="divine:runs"
            )
    except (ValueError, HTTPException) as exc:
        raise ToolInputError(str(getattr(exc, "detail", exc))) from exc
    if job_id is not None:
        await svc.attach_arq_job_id(run.id, job_id)
    return {"ok": True, "run_id": run.public_id, "status": run.status}
