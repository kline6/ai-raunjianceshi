"""生成器端点（M2）——承载基于规则的目标分类器，以及后续任务中的
确定性 + LLM 驱动生成端点。

``POST /generators/classify`` 是纯规则（不用 LLM）。它返回推荐的
:class:`TargetKind`、MCP 服务商名称 + 策略。服务商 ``id`` 只在
**调用方自己的工作区**内按名称解析——若该名称的服务商注册在别的
工作区，则保持 ``null``（不跨租户泄漏）。
"""

from __future__ import annotations

import contextlib
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from divine_agent.generators.classifier import classify
from divine_agent.generators.recorder import (
    RecorderSessionExpired,
    RecorderSessionManager,
    RecorderSessionNotFound,
)
from divine_db.repositories.generator_runs import GeneratorRunRepo
from divine_db.repositories.llm_configs import LLMConfigRepo
from divine_db.repositories.mcp_providers import McpProviderRepo
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.recorder_sessions import RecorderSessionRepo
from divine_db.repositories.suites import SuiteRepo
from divine_mcp.invoker import McpInvoker, NullPublisher
from divine_mcp.pool import McpPool
from divine_mcp.registry import McpRegistry
from divine_shared.domain.enums import Role, TargetKind
from divine_shared.schemas.generator_input import (
    ClassificationResult,
    CrawlerGenerateRequest,
    GenerationInput,
    GeneratorSseEvent,
    McpDiscoveryGenerateRequest,
    OpenApiGenerateRequest,
    PrdGenerateRequest,
    RecorderEvent,
    RecorderFinalizeRequest,
    RecorderSessionStartRequest,
    RecorderSessionStartResponse,
    RecorderSyncRequest,
    UrlSemanticGenerateRequest,
)

from divine_api.auth.db import async_session_maker, get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext
from divine_api.deps.tier import require_llm_ready
from divine_api.routers.test_cases import _detail_with_steps
from divine_api.schemas.test_case import TestCaseDetail
from divine_api.services.generator_service import (
    GeneratorService,
    SuiteNotInWorkspaceError,
)
from divine_api.services.llm_credentials import resolve_for_config

router = APIRouter(prefix="/api/v1", tags=["generators"])

log = logging.getLogger(__name__)

# 生成会变更工作区（创建 DRAFT 用例）→ 需 QA 及以上。
_WRITER_ROLES: set[Role] = {Role.QA, Role.ADMIN, Role.OWNER}


def _format_sse(event: GeneratorSseEvent) -> str:
    """把单个事件渲染成线路格式的 SSE 帧（``event:``/``data:``/空行）。"""
    return f"event: {event.kind}\ndata: {json.dumps(event.data)}\n\n"


# 确定性分类器不需要 LLM，也不需要执行 MCP。
@router.post("/generators/classify", response_model=ClassificationResult)
async def classify_input(
    payload: GenerationInput,
    ctx: TenantContext = Depends(require_role({Role.QA, Role.ADMIN, Role.OWNER})),
    session: AsyncSession = Depends(get_async_session),
) -> ClassificationResult:
    """把生成输入分类为目标类型 + 推荐策略 / MCP。"""
    result = classify(payload)
    provider = await McpProviderRepo(session).get_by_name(
        workspace_id=ctx.workspace_id, name=result.recommended_mcp.name
    )
    if provider is not None:
        result.recommended_mcp.id = provider.id
    return result


def _build_generator_service(
    session: AsyncSession, http_client: httpx.AsyncClient
) -> GeneratorService:
    """用会话 + HTTP 客户端组合出 :class:`GeneratorService`。"""
    return GeneratorService(
        session,
        GeneratorRunRepo(session),
        SuiteRepo(session),
        ProjectRepo(session),
        http_client,
    )


# 确定性的 OpenAPI → 契约测试集生成。纯规则（不用 LLM）。
# 通过 SSE 流式发送 ``progress``/``case``/``complete``
# （或单个 ``error``）。生成会创建 DRAFT 用例 → QA+ 门禁。
@router.post("/generators/openapi")
async def generate_openapi(
    payload: OpenApiGenerateRequest,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> StreamingResponse:
    """从 OpenAPI 3.0 规格按操作生成契约测试集（SSE）。"""
    # 为（可选的）规格拉取自带 HTTP 客户端——流结束时关闭。
    http_client = httpx.AsyncClient(timeout=30.0)
    svc = _build_generator_service(session, http_client)

    # 先解析测试集，使未知 / 跨工作区的目标以真正的 404 暴露，
    # 而不是带内的 SSE 错误。``run_openapi`` 会再检查一次，但在这里
    # 做就能在开启事件流之前给出答复。
    if not await svc.suite_in_scope(payload.target_suite_id, ctx.workspace_id):
        await http_client.aclose()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")

    # M3-8：仅在请求边界用例富化时才解析工作区的当前 LLM。
    # 缺失**不是**错误——确定性测试集照常运行，
    # 服务会发一帧 ``llm_enrich_skipped``（ZERO 优先）。
    llm_credential = None
    llm_model = None
    if payload.options.include_llm_edge_cases:
        config = await LLMConfigRepo(session).get_active(ctx.workspace_id)
        if config is not None:
            llm_credential = await resolve_for_config(session, config)
            llm_model = config.model

    async def stream() -> AsyncIterator[bytes]:
        try:
            async for event in svc.run_openapi(
                ctx.workspace_id,
                ctx.user_id,
                payload,
                llm_credential=llm_credential,
                llm_model=llm_model,
            ):
                yield _format_sse(event).encode()
        except SuiteNotInWorkspaceError:
            # 防御性处理——前面的检查已覆盖此情况；若中途状态变更，
            # 发一帧错误而不是中断整个流。
            err = GeneratorSseEvent(
                kind="error",
                data={"code": "RESOURCE_NOT_FOUND", "message": "suite not found"},
            )
            yield _format_sse(err).encode()
        finally:
            await http_client.aclose()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# LLM 驱动的 PRD → 测试用例生成（M3-6）。就绪
# 门禁要求存在有效的 ``LLMConfig``（否则 409 ``LLM_NOT_READY``）。
# 通过 SSE 流式发送 ``progress``/``case``/``complete``（或单个 ``error``）。QA+ 门禁。
@router.post("/generators/prd", dependencies=[Depends(require_llm_ready)])
async def generate_prd(
    payload: PrdGenerateRequest,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> StreamingResponse:
    """经 LLM 代理从 PRD / 用户故事生成 DRAFT 用例（SSE）。"""
    # 就绪装饰器已保证工作区有有效的 LLM。
    # 若工作区实际上处于 ZERO → 在开启流之前就拒绝。
    config = await LLMConfigRepo(session).get_active(ctx.workspace_id)
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="no active LLM configured for this workspace",
        )

    # PRD 生成从不通过 HTTP 拉取，但 GeneratorService 的构造器
    # 需要一个客户端；给它一个随退出关闭的。
    http_client = httpx.AsyncClient(timeout=30.0)
    await http_client.aclose()
    svc = _build_generator_service(session, http_client)
    if not await svc.suite_in_scope(payload.target_suite_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")

    credential = await resolve_for_config(session, config)

    async def stream() -> AsyncIterator[bytes]:
        try:
            async for event in svc.run_prd(
                ctx.workspace_id,
                ctx.user_id,
                payload,
                credential=credential,
                model=config.model,
            ):
                yield _format_sse(event).encode()
        except SuiteNotInWorkspaceError:
            err = GeneratorSseEvent(
                kind="error",
                data={"code": "RESOURCE_NOT_FOUND", "message": "suite not found"},
            )
            yield _format_sse(err).encode()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# LLM 驱动的语义 URL → FE_WEB 旅程生成（M3-7）：
# 就绪要求存在有效的 ``LLMConfig``（409）。把意图分解为
# 由 playwright-mcp 驱动的浏览器旅程。SSE。QA+ 门禁。
@router.post("/generators/url-semantic", dependencies=[Depends(require_llm_ready)])
async def generate_url_semantic(
    payload: UrlSemanticGenerateRequest,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> StreamingResponse:
    """从 URL + 自然语言意图生成 FE_WEB 旅程用例（SSE）。"""
    config = await LLMConfigRepo(session).get_active(ctx.workspace_id)
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="no active LLM configured for this workspace",
        )

    http_client = httpx.AsyncClient(timeout=30.0)
    await http_client.aclose()
    svc = _build_generator_service(session, http_client)
    if not await svc.suite_in_scope(payload.target_suite_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")

    credential = await resolve_for_config(session, config)

    async def stream() -> AsyncIterator[bytes]:
        try:
            async for event in svc.run_url_semantic(
                ctx.workspace_id,
                ctx.user_id,
                payload,
                credential=credential,
                model=config.model,
            ):
                yield _format_sse(event).encode()
        except SuiteNotInWorkspaceError:
            err = GeneratorSseEvent(
                kind="error",
                data={"code": "RESOURCE_NOT_FOUND", "message": "suite not found"},
            )
            yield _format_sse(err).encode()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _provider_target_kind(is_default_for_target: dict[str, object]) -> TargetKind:
    """从服务商的路由映射中挑出它的主 :class:`TargetKind`。

    第一个标记为 ``True`` 且指向有效 ``TargetKind`` 的键胜出；否则
    ``CUSTOM``（该服务商默认不路由任何类型，因此用例保持通用）。
    """
    for key, value in is_default_for_target.items():
        if value:
            try:
                return TargetKind(key)
            except ValueError:
                continue
    return TargetKind.CUSTOM


# LLM 驱动的 MCP 工具发现 → 测试用例生成（M3-9）：
# 就绪要求存在有效的 ``LLMConfig``（409）。目标是已注册的 MCP
# 服务商，并从其持久化的工具目录提出用例。SSE。QA+ 门禁。
@router.post("/generators/mcp-discovery", dependencies=[Depends(require_llm_ready)])
async def generate_mcp_discovery(
    payload: McpDiscoveryGenerateRequest,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> StreamingResponse:
    """通过探索已注册 MCP 服务商的工具生成 DRAFT 用例（SSE）。"""
    config = await LLMConfigRepo(session).get_active(ctx.workspace_id)
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="no active LLM configured for this workspace",
        )

    provider_repo = McpProviderRepo(session)
    mcp_provider = await provider_repo.get_by_id(payload.mcp_provider_id)
    # 工作区自有或内置（workspace_id 为 NULL）；绝不会是其他租户的。
    if mcp_provider is None or mcp_provider.workspace_id not in (ctx.workspace_id, None):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="provider not found")

    raw_tools = mcp_provider.config_json.get("tools", [])
    mcp_tools = [t for t in raw_tools if isinstance(t, dict)] if isinstance(raw_tools, list) else []
    target_kind = _provider_target_kind(mcp_provider.is_default_for_target or {})

    http_client = httpx.AsyncClient(timeout=30.0)
    await http_client.aclose()
    svc = _build_generator_service(session, http_client)
    if not await svc.suite_in_scope(payload.target_suite_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")

    credential = await resolve_for_config(session, config)

    async def stream() -> AsyncIterator[bytes]:
        try:
            async for event in svc.run_mcp_discovery(
                ctx.workspace_id,
                ctx.user_id,
                payload,
                credential=credential,
                model=config.model,
                mcp_provider_name=mcp_provider.name,
                mcp_target_kind=target_kind,
                mcp_tools=mcp_tools,
            ):
                yield _format_sse(event).encode()
        except SuiteNotInWorkspaceError:
            err = GeneratorSseEvent(
                kind="error",
                data={"code": "RESOURCE_NOT_FOUND", "message": "suite not found"},
            )
            yield _format_sse(err).encode()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _build_mcp_invoker(
    workspace_id: str,
    request: Request,
) -> McpInvoker:
    """为生成器组合真实的 :class:`McpInvoker`（内置服务商）。

    与执行器的接线方式一致（``apps/runner/.../worker.py``）：按请求新建
    注册表并预置内置服务商（使 ``playwright-mcp`` 可解析）、
    新建 :class:`McpPool`、用应用级 ``ws_redis``（本地模式无 Redis 时
    回落到 :class:`NullPublisher`）做工具遥测，用
    ``async_session_maker`` 写审计行。``health=None``（API 进程上没有
    健康监视器）意味着把每个可路由的服务商都视为健康。
    """
    registry = McpRegistry()
    registry.register_builtin(workspace_id)
    redis_client = getattr(request.app.state, "ws_redis", None)
    if redis_client is None:
        redis_client = NullPublisher()
    return McpInvoker(
        registry=registry,
        pool=McpPool(),
        health=None,
        redis_client=redis_client,
        audit_session_factory=async_session_maker,
        # 执行层门禁：爬虫与录制器可在 Tier ZERO 下运行，无需 LLM。
        llm_ready_guard=None,
    )


# 启发式 URL 爬虫 → FE_WEB 冒烟 + 表单测试集。驱动 ``playwright-mcp`` 对站点做 BFS，
# 并通过 SSE 流式发送 ``progress``/``case``/``complete``。QA+ 门禁（它会
# 创建 DRAFT 用例）。
@router.post("/generators/crawler")
async def generate_crawler(
    payload: CrawlerGenerateRequest,
    request: Request,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> StreamingResponse:
    """通过爬取起始 URL 生成冒烟 + 表单测试集（SSE）。"""
    # 爬虫自身从不通过 HTTP 拉取规格，但 GeneratorService 的
    # 构造器需要一个客户端；给它一个限定在本请求内的。
    http_client = httpx.AsyncClient(timeout=30.0)
    invoker = _build_mcp_invoker(ctx.workspace_id, request)
    svc = GeneratorService(
        session,
        GeneratorRunRepo(session),
        SuiteRepo(session),
        ProjectRepo(session),
        http_client,
        mcp_invoker=invoker,
    )

    # 先解析测试集，使未知 / 跨工作区的目标在发出任何事件字节之前
    # 就是真正的 404（run_crawler 会再防御性地检查一次）。
    if not await svc.suite_in_scope(payload.target_suite_id, ctx.workspace_id):
        await http_client.aclose()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")

    async def stream() -> AsyncIterator[bytes]:
        try:
            async for event in svc.run_crawler(ctx.workspace_id, ctx.user_id, payload):
                yield _format_sse(event).encode()
        except SuiteNotInWorkspaceError:
            err = GeneratorSseEvent(
                kind="error",
                data={"code": "RESOURCE_NOT_FOUND", "message": "suite not found"},
            )
            yield _format_sse(err).encode()
        finally:
            await http_client.aclose()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# M2 Task 4——实况浏览器录制器
# ---------------------------------------------------------------------------
#
# 确定性的「事件 → 步骤」映射。会话开启一次
# Playwright-MCP 录制，事件经 WS 网关（``recorder:<id>``
# 房间）流出，``/finalize`` 把捕获的日志转换成 DRAFT TestCase。三个
# 端点都需 QA+（它们会创建 / 变更会话与用例）。


class RecorderSessionDetailResponse(BaseModel):
    """进行中或历史录制会话的详细响应。"""

    id: str
    workspace_id: str
    project_id: str
    start_url: str
    status: str
    ws_room: str
    browser_url: str | None = None
    is_headed_active: bool = False
    hud_finished: bool = False
    captured_events_count: int
    captured_events: list[dict[str, Any]]
    expires_at: datetime
    started_at: datetime


class SolveCaptchaRequest(BaseModel):
    image_base64: str | None = None
    image_selector: str = "img"
    input_selector: str = "input"
    captcha_type: str = "auto"
    force_uppercase: bool = False


class SolveCaptchaResponse(BaseModel):
    status: str
    text: str
    source: str
    error: str | None = None


_AGENT_JS_PATH = (
    Path(__file__).resolve().parents[5] / "apps" / "web" / "public" / "recorder_agent.js"
)
_AGENT_JS_CACHE: str | None = None


def _get_agent_js() -> str:
    if _AGENT_JS_PATH.is_file():
        return _AGENT_JS_PATH.read_text(encoding="utf-8")
    return "// Divine recorder agent"


@router.get("/generators/recorder/agent.js", include_in_schema=False)
async def get_recorder_agent_script() -> Response:
    """直接从后端提供客户端录制代理 JS。"""
    return Response(
        content=_get_agent_js(),
        media_type="application/javascript",
        headers={"Access-Control-Allow-Origin": "*"},
    )


@router.post(
    "/generators/recorder/sessions",
    response_model=RecorderSessionStartResponse,
)
async def start_recorder_session(
    payload: RecorderSessionStartRequest,
    request: Request,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> RecorderSessionStartResponse:
    """开启一次实况浏览器录制会话。返回要订阅的 WS 房间。"""
    project = await ProjectRepo(session).get_by_id(payload.project_id)
    if project is None or project.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")

    invoker = _build_mcp_invoker(ctx.workspace_id, request)
    api_base_url = str(request.base_url).rstrip("/") + "/api/v1"
    manager = RecorderSessionManager(
        invoker,
        RecorderSessionRepo(session),
        getattr(request.app.state, "ws_redis", None),
        api_base_url=api_base_url,
    )
    row, browser_url = await manager.start(ctx.workspace_id, ctx.user_id, payload)

    from divine_agent.generators.browser_launcher import (
        has_active_headed_browser,
        is_display_available,
    )

    is_headed = has_active_headed_browser(row.id) or (
        payload.mcp_provider in ("playwright-headed", "headed", "playwright-mcp", "")
        and is_display_available()
    )

    await session.commit()
    return RecorderSessionStartResponse(
        session_id=row.id,
        ws_room=row.ws_room,
        browser_url=browser_url,
        is_headed=is_headed,
        workspace_id=ctx.workspace_id,
        expires_at=row.expires_at,
    )


@router.get(
    "/generators/recorder/sessions/{session_id}",
    response_model=RecorderSessionDetailResponse,
)
async def get_recorder_session(
    session_id: str,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> RecorderSessionDetailResponse:
    """获取某次录制会话的详情与已捕获事件。"""
    repo = RecorderSessionRepo(session)
    row = await repo.get_by_id(session_id, workspace_id=ctx.workspace_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")

    encoded_url = quote(row.start_url, safe="")
    browser_url = f"/api/v1/generators/recorder/sessions/{row.id}/browse?url={encoded_url}&workspaceId={ctx.workspace_id}"

    from divine_agent.generators.browser_launcher import (
        has_active_headed_browser,
        was_hud_finished,
    )

    is_headed_active = has_active_headed_browser(row.id)
    hud_finished = was_hud_finished(row.id)

    return RecorderSessionDetailResponse(
        id=row.id,
        workspace_id=row.workspace_id,
        project_id=row.project_id,
        start_url=row.start_url,
        status=row.status,
        ws_room=row.ws_room,
        browser_url=browser_url,
        is_headed_active=is_headed_active,
        hud_finished=hud_finished,
        captured_events_count=len(row.captured_events_json or []),
        captured_events=row.captured_events_json or [],
        expires_at=row.expires_at,
        started_at=row.started_at,
    )


@router.options("/generators/recorder/sessions/{session_id}/events")
async def options_recorder_session_event(session_id: str, request: Request) -> Response:
    """录制事件的 CORS 预检。"""
    origin = request.headers.get("origin") or "*"
    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
        headers={
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Private-Network": "true",
        },
    )


@router.get(
    "/generators/recorder/sessions/{session_id}/events",
    response_model=dict[str, Any],
)
async def get_recorder_session_events(
    session_id: str,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """通过会话令牌获取进行中录制会话的已捕获事件。"""
    repo = RecorderSessionRepo(session)
    rec_session = await repo.get_by_id(session_id)
    if rec_session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")

    ws_header = request.headers.get("x-workspace-id") or request.query_params.get("workspaceId")
    if ws_header and ws_header.strip() != rec_session.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="session not found in specified workspace",
        )

    origin = request.headers.get("origin") or "*"
    response.headers["Access-Control-Allow-Origin"] = origin
    response.headers["Access-Control-Allow-Credentials"] = "true"
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    return {
        "ok": True,
        "count": len(rec_session.captured_events_json or []),
        "events": rec_session.captured_events_json or [],
    }


@router.post(
    "/generators/recorder/sessions/{session_id}/events",
    response_model=dict[str, Any],
)
async def append_recorder_session_event(
    session_id: str,
    payload: RecorderEvent,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """向进行中的录制会话追加一条捕获到的交互事件。

    通过进行中录制会话的令牌鉴权：查找不可猜测的 session_id，
    校验它处于活动且未过期状态，然后追加事件。设置 CORS 头，
    使跨源录制可用。
    """
    repo = RecorderSessionRepo(session)
    rec_session = await repo.get_by_id(session_id)
    if rec_session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    if rec_session.status != "active":
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail=f"session is {rec_session.status}",
        )
    expires_at = rec_session.expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at < datetime.now(tz=UTC):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="session has expired")

    ws_header = request.headers.get("x-workspace-id") or request.query_params.get("workspaceId")
    if ws_header and ws_header.strip() != rec_session.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="session not found in specified workspace",
        )

    invoker = _build_mcp_invoker(rec_session.workspace_id, request)
    manager = RecorderSessionManager(invoker, repo, getattr(request.app.state, "ws_redis", None))
    try:
        updated_session = await manager.append_event(session_id, rec_session.workspace_id, payload)
    except RecorderSessionNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RecorderSessionExpired as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc

    await session.commit()
    origin = request.headers.get("origin") or "*"
    response.headers["Access-Control-Allow-Origin"] = origin
    response.headers["Access-Control-Allow-Credentials"] = "true"
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    current_count = (
        len(updated_session.captured_events_json)
        if updated_session and updated_session.captured_events_json
        else len(rec_session.captured_events_json or [])
    )
    return {"ok": True, "count": current_count}


@router.options("/generators/recorder/sessions/{session_id}/sync")
async def options_recorder_session_sync(session_id: str, request: Request) -> Response:
    """录制事件同步的 CORS 预检。"""
    origin = request.headers.get("origin") or "*"
    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
        headers={
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "PUT, OPTIONS",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Private-Network": "true",
        },
    )


@router.put(
    "/generators/recorder/sessions/{session_id}/sync",
    response_model=dict[str, Any],
)
async def sync_recorder_session_events(
    session_id: str,
    payload: RecorderSyncRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_async_session),
) -> dict[str, Any]:
    """替换进行中录制会话的全部已捕获事件。"""
    repo = RecorderSessionRepo(session)
    rec_session = await repo.get_by_id(session_id)
    if rec_session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    if rec_session.status != "active":
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail=f"session is {rec_session.status}",
        )
    expires_at = rec_session.expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at < datetime.now(tz=UTC):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="session has expired")

    ws_header = request.headers.get("x-workspace-id") or request.query_params.get("workspaceId")
    if ws_header and ws_header.strip() != rec_session.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="session not found in specified workspace",
        )

    invoker = _build_mcp_invoker(rec_session.workspace_id, request)
    manager = RecorderSessionManager(invoker, repo, getattr(request.app.state, "ws_redis", None))
    try:
        await manager.sync_events(session_id, rec_session.workspace_id, payload.events)
    except RecorderSessionNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RecorderSessionExpired as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc

    await session.commit()
    origin = request.headers.get("origin") or "*"
    response.headers["Access-Control-Allow-Origin"] = origin
    response.headers["Access-Control-Allow-Credentials"] = "true"
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    return {"ok": True, "count": len(payload.events)}


@router.options("/generators/recorder/sessions/{session_id}/solve-captcha")
async def options_recorder_solve_captcha(session_id: str, request: Request) -> Response:
    """录制 solve-captcha 的 CORS 预检。"""
    origin = request.headers.get("origin") or "*"
    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
        headers={
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Allow-Credentials": "true",
            "Access-Control-Allow-Private-Network": "true",
        },
    )


@router.post(
    "/generators/recorder/sessions/{session_id}/solve-captcha",
    response_model=SolveCaptchaResponse,
)
async def solve_recorder_session_captcha(
    session_id: str,
    payload: SolveCaptchaRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_async_session),
) -> SolveCaptchaResponse:
    """在实况录制会话中用视觉 LLM 求解验证码图片。"""
    origin = request.headers.get("origin") or "*"
    response.headers["Access-Control-Allow-Origin"] = origin
    response.headers["Access-Control-Allow-Credentials"] = "true"
    response.headers["Access-Control-Allow-Private-Network"] = "true"

    repo = RecorderSessionRepo(session)
    rec_session = await repo.get_by_id(session_id)
    if rec_session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")

    image_bytes: bytes | None = None
    source = "client_canvas"

    # 1. 先尝试客户端传来的 base64
    if payload.image_base64:
        raw_b64 = payload.image_base64
        if "," in raw_b64:
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            import base64

            image_bytes = base64.b64decode(raw_b64)
        except Exception as e:
            log.warning("recorder.solve_captcha.invalid_base64: %s", e)

    # 2. 混合兜底：从活动的有头浏览器会话经 Playwright CDP 截图
    if not image_bytes:
        from divine_agent.generators.browser_launcher import get_headed_session_page

        page = get_headed_session_page(session_id)
        if page:
            try:
                locator = page.locator(payload.image_selector).first
                await locator.wait_for(state="visible", timeout=5000)
                await locator.evaluate(
                    """async (img) => {
                        if (img && img.tagName && img.tagName.toLowerCase() === "img") {
                            if (img.complete && img.naturalWidth > 0) return true;
                            return new Promise((resolve) => {
                                img.addEventListener("load", () => resolve(true), { once: true });
                                img.addEventListener("error", () => resolve(false), { once: true });
                                setTimeout(() => resolve(img.complete && img.naturalWidth > 0), 4000);
                            });
                        }
                        return true;
                    }"""
                )
                image_bytes = await locator.screenshot(type="png")
                source = "playwright_snapshot"
            except Exception as e:
                log.error("recorder.solve_captcha.playwright_snapshot_failed: %s", e)
                return SolveCaptchaResponse(
                    status="error",
                    text="",
                    source="playwright_snapshot",
                    error=f"Failed to capture element screenshot: {e}",
                )

    if not image_bytes:
        return SolveCaptchaResponse(
            status="error",
            text="",
            source="none",
            error="No image data provided and headed browser snapshot unavailable",
        )

    # 3. 解析 LLM 服务商并调用视觉求解器
    from divine_agent.generators.captcha_solver import solve_captcha_image
    from divine_agent.providers.litellm_router import get_provider

    llm_repo = LLMConfigRepo(session)
    config = await llm_repo.get_active(rec_session.workspace_id)
    if config is None:
        return SolveCaptchaResponse(
            status="error",
            text="",
            source="none",
            error="Workspace has no active LLM configured for vision fallback",
        )

    credential = await resolve_for_config(session, config)
    provider = get_provider(
        credential.provider,
        api_key=credential.api_key,
        base_url=credential.base_url,
        extra_headers=credential.extra_headers or None,
        extra_body=credential.extra_body or None,
    )
    model = config.model

    try:
        resolved_text = await solve_captcha_image(
            image_bytes,
            llm_router=provider,
            model=model,
            force_uppercase=payload.force_uppercase,
            captcha_type=payload.captcha_type,  # type: ignore[arg-type]
        )
        return SolveCaptchaResponse(
            status="success",
            text=resolved_text,
            source=source,
        )
    except Exception as e:
        log.exception("recorder.solve_captcha.error: %s", e)
        return SolveCaptchaResponse(
            status="error",
            text="",
            source=source,
            error=str(e),
        )


@router.post(
    "/generators/recorder/sessions/{session_id}/finalize",
    response_model=TestCaseDetail,
)
async def finalize_recorder_session(
    session_id: str,
    payload: RecorderFinalizeRequest,
    request: Request,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> TestCaseDetail:
    """把会话捕获的事件转换成 DRAFT TestCase 并返回。"""
    # 录制收尾从不通过 HTTP 拉取，但 GeneratorService 的
    # 构造器需要一个客户端；给它一个随退出关闭的。
    http_client = httpx.AsyncClient(timeout=30.0)
    await http_client.aclose()
    svc = GeneratorService(
        session,
        GeneratorRunRepo(session),
        SuiteRepo(session),
        ProjectRepo(session),
        http_client,
    )
    target_suite_id = payload.target_suite_id
    if not target_suite_id:
        rec_session = await RecorderSessionRepo(session).get_by_id(
            session_id, workspace_id=ctx.workspace_id
        )
        if rec_session:
            suites = await SuiteRepo(session).list_by_project(rec_session.project_id)
            if suites:
                target_suite_id = suites[0].id

    if not target_suite_id or not await svc.suite_in_scope(target_suite_id, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="suite not found")

    if not payload.name:
        payload.name = f"Recorded Test ({session_id[:8]})"

    invoker = _build_mcp_invoker(ctx.workspace_id, request)
    manager = RecorderSessionManager(
        invoker, RecorderSessionRepo(session), getattr(request.app.state, "ws_redis", None)
    )
    try:
        _row, draft = await manager.finalize(session_id, ctx.workspace_id, ctx.user_id, payload)
    except RecorderSessionNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RecorderSessionExpired as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc

    case_id = await svc.persist_recorder_case(
        draft, suite_id=target_suite_id, workspace_id=ctx.workspace_id
    )
    await manager.mark_finalized(session_id, ctx.workspace_id, case_id)
    with contextlib.suppress(Exception):
        from divine_agent.generators.browser_launcher import close_headed_browser

        await close_headed_browser(session_id, cleanup_storage=True)
    await session.commit()
    return await _detail_with_steps(request, session, ctx.workspace_id, case_id)


@router.post(
    "/generators/recorder/sessions/{session_id}/resume",
    response_model=RecorderSessionStartResponse,
)
async def resume_recorder_session(
    session_id: str,
    request: Request,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> RecorderSessionStartResponse:
    """恢复进行中的录制会话（例如浏览器被误关之后）。"""
    repo = RecorderSessionRepo(session)
    sess_row = await repo.get_by_id(session_id, workspace_id=ctx.workspace_id)
    if sess_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")

    invoker = _build_mcp_invoker(ctx.workspace_id, request)
    api_base_url = str(request.base_url).rstrip("/") + "/api/v1"
    manager = RecorderSessionManager(
        invoker,
        repo,
        getattr(request.app.state, "ws_redis", None),
        api_base_url=api_base_url,
    )
    try:
        row, browser_url = await manager.resume(session_id, ctx.workspace_id, ctx.user_id)
    except RecorderSessionNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RecorderSessionExpired as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc

    from divine_agent.generators.browser_launcher import (
        has_active_headed_browser,
        is_display_available,
    )

    is_headed = has_active_headed_browser(row.id) or (
        sess_row.mcp_provider in ("playwright-headed", "headed", "playwright-mcp", "")
        and is_display_available()
    )
    return RecorderSessionStartResponse(
        session_id=row.id,
        ws_room=row.ws_room,
        browser_url=browser_url,
        is_headed=is_headed,
        workspace_id=ctx.workspace_id,
        expires_at=row.expires_at,
    )


@router.delete(
    "/generators/recorder/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def cancel_recorder_session(
    session_id: str,
    request: Request,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """取消进行中的录制会话（在其生命周期内幂等）。"""
    invoker = _build_mcp_invoker(ctx.workspace_id, request)
    manager = RecorderSessionManager(
        invoker, RecorderSessionRepo(session), getattr(request.app.state, "ws_redis", None)
    )
    try:
        await manager.cancel(session_id, ctx.workspace_id)
    except RecorderSessionNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except RecorderSessionExpired as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    await session.commit()


# ---------------------------------------------------------------------------
# M6-1——差异感知的用例选择
# ---------------------------------------------------------------------------
# LLM 驱动的 diff → 用例选择（M6-3）。没有已校验的工作区
# LLM 时回落到完整测试集。非流式 JSON 响应。


class DiffSelectRequest(BaseModel):
    """POST /generators/diff-select 的请求体。"""

    suite_id: str
    diff_text: str  # 原始 unified diff，最大 50 KB


class DiffSelectResponse(BaseModel):
    """POST /generators/diff-select 的响应体。"""

    selected_case_ids: list[str]
    rationale: str | None
    selection_mode: str  # "llm" | "fallback_full"
    parsed_files_count: int


@router.post(
    "/generators/diff-select",
    response_model=DiffSelectResponse,
)
async def diff_select(
    payload: DiffSelectRequest,
    ctx: TenantContext = Depends(require_role(_WRITER_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> DiffSelectResponse:
    """通过 LLM 影响面分析为 PR diff 选出相关测试用例（M6）。

    存在已校验的工作区 LLM 时，端点会识别最可能捕获
    ``diff_text`` 所引入回归的用例。否则返回测试集中的**全部**
    用例，使 CI 始终有安全的兜底。

    ``diff_text`` 不得超过 50 000 字符；超出则返回 400。
    测试集必须属于调用方的工作区；当测试集没有用例时
    返回 404。
    """
    from divine_agent.generators.diff_selector import parse_diff

    from divine_api.services.diff_selection_service import (
        DiffSelectionService,
        DiffTooLargeError,
        SuiteNotFoundError,
    )

    _MAX_DIFF_CHARS = 50_000
    if len(payload.diff_text) > _MAX_DIFF_CHARS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"diff_text exceeds {_MAX_DIFF_CHARS} characters",
        )

    # 先解析 diff，使回落到完整测试集时也能返回 parsed_files_count。
    changed_files = parse_diff(payload.diff_text)

    svc = DiffSelectionService(session)
    try:
        result = await svc.select(
            suite_id=payload.suite_id,
            diff_text=payload.diff_text,
            workspace_id=ctx.workspace_id,
        )
    except SuiteNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="suite not found",
        ) from exc
    except DiffTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return DiffSelectResponse(
        selected_case_ids=result.selected_case_ids,
        rationale=result.rationale if result.selection_mode == "llm" else None,
        selection_mode=result.selection_mode,
        parsed_files_count=len(changed_files),
    )
