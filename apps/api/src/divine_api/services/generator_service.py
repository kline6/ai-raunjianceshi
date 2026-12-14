"""GeneratorService——编排确定性生成 + 持久化（M2）。

``run_openapi`` 驱动确定性的 :class:`OpenApiGenerator`：它创建一条
:class:`GeneratorRun` 行（``source="openapi"``），遍历生成的
:class:`TestCaseDraft`，把每个持久化为 ``DRAFT`` :class:`TestCase`（+ 其
步骤 + 标签）并关联到 ``target_suite_id``，并按阶段流式发送一条
:class:`GeneratorSseEvent`（``progress`` → ``case`` → ``complete``）。

规格 / 解析失败会产生单条结构化 ``error`` 事件并停止——
HTTP 层保持 200 SSE 流打开，让客户端读到错误
帧（请求本身是良构的；*规格*不是）。

该生成路径是确定性的，不调用 LLM。所有 MCP 接线
都推迟到运行时，经渲染后的 ``mcp.api.request`` 步骤代码完成；
本服务从不调用 MCP 服务器。
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict
from decimal import Decimal
from typing import TYPE_CHECKING

from divine_agent.generators.mcp_discovery import McpDiscoveryGenerator
from divine_agent.generators.openapi_enrich import OpenApiEnricher
from divine_agent.generators.openapi_generator import OpenApiGenerator, OpenApiSpecError
from divine_agent.generators.prd import PrdGenerator
from divine_agent.generators.url_crawler import UrlCrawler
from divine_agent.generators.url_semantic import UrlSemanticGenerator
from divine_agent.graphs._util import TRUNCATED
from divine_core.llm_credentials import ResolvedCredential
from divine_db.audit import write_audit
from divine_db.models.case import CaseTag, TestCase, TestStep
from divine_db.models.generator_run import GeneratorRun
from divine_db.public_id import set_workspace_id
from divine_db.repositories.agent_sessions import AgentSessionCreate, AgentSessionRepo
from divine_shared.domain.enums import AgentSessionKind, CaseStatus, TargetKind
from divine_shared.schemas.generator_input import (
    CrawlerGenerateRequest,
    GeneratorSseEvent,
    McpDiscoveryGenerateRequest,
    OpenApiGenerateRequest,
    PrdGenerateRequest,
    TestCaseDraft,
    UrlSemanticGenerateRequest,
)
from divine_shared.text import derive_slug, derive_title
from opentelemetry import trace

from divine_api.services.llm_credentials import provider_for_credential
from divine_api.services.prompt_resolver import resolve_and_pin

if TYPE_CHECKING:
    import httpx
    from divine_db.repositories.generator_runs import GeneratorRunRepo
    from divine_db.repositories.projects import ProjectRepo
    from divine_db.repositories.suites import SuiteRepo
    from divine_mcp.invoker import McpInvoker
    from sqlalchemy.ext.asyncio import AsyncSession

tracer = trace.get_tracer("divine.generators")

_TRUNCATED_MESSAGE = (
    "The model hit its output limit before returning test cases. Retry, shorten the "
    "input, or choose a model with a larger output limit."
)


def _error_message(code: str, default: str) -> str:
    """生成器错误码的面向用户文案；遗留码用 ``default``。"""
    return {
        TRUNCATED: _TRUNCATED_MESSAGE,
        "INVALID_MODEL_RESPONSE": "模型未返回可解析的用例对象，请重试。",
        "INVALID_CASE_FIELD": "模型返回的用例字段缺失或类型错误。",
        "NO_USABLE_CASES": "模型返回的用例均缺少有效标题或可执行步骤。",
        "PROVIDER_UNAVAILABLE": "无法连接模型服务，请检查工作区的模型配置后重试。",
    }.get(code, default)


class SuiteNotInWorkspaceError(Exception):
    """``target_suite_id`` 未解析为工作区中的活跃测试集。

        路由把它映射为 ``404``（**绝不** 403），使调用方无法探测
        其他工作区测试集的存在性。
    """

    def __init__(self, suite_id: str) -> None:
        super().__init__(f"suite {suite_id} not found in workspace")
        self.suite_id = suite_id


class GeneratorService:
    """确定性生成器编排器。每请求一个实例。"""

    def __init__(
        self,
        db_session: AsyncSession,
        generator_run_repo: GeneratorRunRepo,
        suite_repo: SuiteRepo,
        project_repo: ProjectRepo,
        http_client: httpx.AsyncClient,
        mcp_invoker: McpInvoker | None = None,
    ) -> None:
        self._session = db_session
        self._run_repo = generator_run_repo
        self._suite_repo = suite_repo
        self._project_repo = project_repo
        self._http = http_client
        # 注入使爬虫在测试中可打桩；路由为生产爬取接线
        # 真正的调用器（注册表 + 池 + redis + 审计）。
        self._mcp_invoker = mcp_invoker

    # ------------------------------------------------------------------

    async def suite_in_scope(self, suite_id: str, workspace_id: str) -> bool:
        """返回 ``suite_id`` 是否是 ``workspace_id`` 拥有的活跃测试集。"""
        suite = await self._suite_repo.get_active_by_id(suite_id)
        if suite is None:
            return False
        project = await self._project_repo.get_by_id(suite.project_id)
        return project is not None and project.workspace_id == workspace_id

    @staticmethod
    def _as_user_uuid(user_id: str) -> uuid.UUID | None:
        try:
            return uuid.UUID(user_id)
        except (ValueError, AttributeError):
            return None

    # ------------------------------------------------------------------

    async def run_openapi(
        self,
        workspace_id: str,
        user_id: str,
        request: OpenApiGenerateRequest,
        *,
        llm_credential: ResolvedCredential | None = None,
        llm_model: str | None = None,
    ) -> AsyncIterator[GeneratorSseEvent]:
        """把 OpenAPI 生成生命周期以 SSE 事件流式发出。

                先校验测试集在作用域内（抛
                :class:`SuiteNotInWorkspaceError`，使路由在发出任何流字节 *之前*
                映射为 404）。此后由生成器驱动主体；规格错误
                变成 ``error`` 事件而不是异常。

                当设置了 ``request.options.include_llm_edge_cases`` **且**调用方
                传入已解析的 LLM（``llm_provider``/``llm_model``）时，第二遍会加入
                边界 / 模糊 / 负向边界用例（M3-8）。确定性内核总是
                先跑；LLM 那遍是纯增强，未配置 LLM 时被优雅跳过
                （``llm_enrich_skipped`` 进度帧）。
        """
        if not await self.suite_in_scope(request.target_suite_id, workspace_id):
            raise SuiteNotInWorkspaceError(request.target_suite_id)

        with tracer.start_as_current_span("generator.openapi") as span:
            span.set_attribute("generator.source", "openapi")
            span.set_attribute("workspace.id", workspace_id)
            start = time.perf_counter()

            run = GeneratorRun(
                workspace_id=workspace_id,
                source="openapi",
                input_meta_json={
                    "target_suite_id": request.target_suite_id,
                    "spec_url": request.spec_url,
                    "has_inline_content": request.spec_content is not None,
                    "options": request.options.model_dump(),
                },
                output_case_ids_json=[],
                created_by_user_id=self._as_user_uuid(user_id),
            )
            self._session.add(run)
            await self._session.flush()
            run_id = run.id

            generator = OpenApiGenerator(self._http, request.options)
            try:
                await generator.fetch_spec(request.spec_url, request.spec_content)
            except OpenApiSpecError as exc:
                span.set_attribute("generator.error", str(exc))
                # 保留（空的）执行行以便追溯；提交，使该错误
                # 即使没有产出用例也可被审计。
                await self._finalize(run, workspace_id, user_id, public_ids=[], duration_ms=0)
                await self._session.commit()
                yield GeneratorSseEvent(
                    kind="error",
                    data={"code": "INVALID_SPEC", "message": str(exc)},
                )
                return

            yield GeneratorSseEvent(
                kind="progress",
                data={"phase": "parsed", "generator_run_id": run_id},
            )

            public_ids: list[str] = []
            async for draft in generator.generate():
                public_id = await self._persist_case(
                    draft, suite_id=request.target_suite_id, workspace_id=workspace_id
                )
                public_ids.append(public_id)
                yield GeneratorSseEvent(
                    kind="case",
                    data={
                        "public_id": public_id,
                        "name": draft.name,
                        "case_kind": draft.generated_from.get("case_kind"),
                        "tags": draft.tags,
                    },
                )

            # M3-8：在契约测试集之上可选的 LLM 边界用例增强。
            if request.options.include_llm_edge_cases:
                async for event in self._enrich_openapi(
                    generator,
                    workspace_id,
                    user_id,
                    request,
                    public_ids=public_ids,
                    llm_credential=llm_credential,
                    llm_model=llm_model,
                ):
                    yield event

            duration_ms = int((time.perf_counter() - start) * 1000)
            span.set_attribute("generator.cases_created", len(public_ids))
            await self._finalize(
                run, workspace_id, user_id, public_ids=public_ids, duration_ms=duration_ms
            )
            await self._session.commit()

            yield GeneratorSseEvent(
                kind="complete",
                data={
                    "generator_run_id": run_id,
                    "target_suite_id": request.target_suite_id,
                    "cases_created": len(public_ids),
                    "public_ids": public_ids,
                    "duration_ms": duration_ms,
                },
            )

    async def _enrich_openapi(
        self,
        generator: OpenApiGenerator,
        workspace_id: str,
        user_id: str,
        request: OpenApiGenerateRequest,
        *,
        public_ids: list[str],
        llm_credential: ResolvedCredential | None,
        llm_model: str | None,
    ) -> AsyncIterator[GeneratorSseEvent]:
        """追加 LLM 边界用例（M3-8）。产出 ``progress`` + 每条边的 ``case``。

                就地修改 ``public_ids``，使调用方的 ``complete`` 帧计入
                这些边界用例。未配置 LLM → 单条 ``llm_enrich_skipped`` 帧
                （优雅 ZERO 降级）；确定性测试集已持久化。
        """
        if not (llm_credential and llm_model):
            yield GeneratorSseEvent(
                kind="progress",
                data={"phase": "llm_enrich_skipped", "reason": "no active LLM"},
            )
            return

        yield GeneratorSseEvent(kind="progress", data={"phase": "llm_enrich"})

        prompt_content, prompt_row = await resolve_and_pin(
            self._session, workspace_id=workspace_id, prompt_name="enrich-openapi-edges"
        )
        agent_repo = AgentSessionRepo(self._session)
        agent_session = await agent_repo.create(
            AgentSessionCreate(
                workspace_id=workspace_id,
                kind=AgentSessionKind.GENERATION,
                model_id=llm_model,
                provider=llm_credential.provider,
                user_id=self._as_user_uuid(user_id),
                prompt_version_id=prompt_row.id,
                temperature=0.2,
                metadata_json={"source": "openapi-enrich"},
            )
        )

        provider = provider_for_credential(llm_credential)
        enricher = OpenApiEnricher(provider, model=llm_model, prompt_override=prompt_content)
        result = await enricher.enrich(generator.op_summaries())

        if result.error:
            await agent_repo.complete(agent_session.id, status="error")
            yield GeneratorSseEvent(
                kind="progress",
                data={"phase": "llm_enrich_failed", "reason": result.error},
            )
            return

        for draft in result.drafts:
            public_id = await self._persist_case(
                draft,
                suite_id=request.target_suite_id,
                workspace_id=workspace_id,
                generated_by="openapi-enricher",
            )
            public_ids.append(public_id)
            yield GeneratorSseEvent(
                kind="case",
                data={
                    "public_id": public_id,
                    "name": draft.name,
                    "case_kind": draft.generated_from.get("case_kind"),
                    "tags": draft.tags,
                    "llm_edge": True,
                },
            )

        usage = result.usage
        await agent_repo.complete(
            agent_session.id,
            cost_usd=Decimal(str(usage.cost_usd)) if usage else None,
            tokens_in=usage.tokens_in if usage else 0,
            tokens_out=usage.tokens_out if usage else 0,
        )

    # ------------------------------------------------------------------

    async def run_crawler(
        self, workspace_id: str, user_id: str, request: CrawlerGenerateRequest
    ) -> AsyncIterator[GeneratorSseEvent]:
        """把启发式爬虫生成生命周期以 SSE 事件流式发出。

                先校验测试集在作用域内（抛
                :class:`SuiteNotInWorkspaceError`，使路由在发出任何流字节 *之前*
                映射为 404），然后在 ``playwright-mcp`` 上驱动 :class:`UrlCrawler`：
                每个访问过的页面一个冒烟（+ 可选表单）DRAFT 用例。
                需要注入 :class:`McpInvoker`；缺失属于接线错误而非
                用户错误，因此它抛异常而不是发出 SSE ``error`` 帧。
        """
        if not await self.suite_in_scope(request.target_suite_id, workspace_id):
            raise SuiteNotInWorkspaceError(request.target_suite_id)
        if self._mcp_invoker is None:  # pragma: no cover —— 接线守卫
            raise RuntimeError("GeneratorService.run_crawler requires an McpInvoker")

        with tracer.start_as_current_span("generator.crawler") as span:
            span.set_attribute("generator.source", "crawler")
            span.set_attribute("workspace.id", workspace_id)
            start = time.perf_counter()

            run = GeneratorRun(
                workspace_id=workspace_id,
                source="crawler",
                input_meta_json={
                    "target_suite_id": request.target_suite_id,
                    "start_url": request.start_url,
                    "auth_kind": request.auth.kind,
                    "options": request.options.model_dump(),
                },
                output_case_ids_json=[],
                created_by_user_id=self._as_user_uuid(user_id),
            )
            self._session.add(run)
            await self._session.flush()
            run_id = run.id

            yield GeneratorSseEvent(
                kind="progress",
                data={"phase": "crawling", "generator_run_id": run_id},
            )

            crawler = UrlCrawler(self._mcp_invoker, request.options, request.auth)
            public_ids: list[str] = []
            async for draft in crawler.crawl(request.start_url, workspace_id):
                public_id = await self._persist_case(
                    draft,
                    suite_id=request.target_suite_id,
                    workspace_id=workspace_id,
                    generated_by="url-crawler",
                )
                public_ids.append(public_id)
                yield GeneratorSseEvent(
                    kind="case",
                    data={
                        "public_id": public_id,
                        "name": draft.name,
                        "case_kind": draft.generated_from.get("case_kind"),
                        "tags": draft.tags,
                    },
                )

            duration_ms = int((time.perf_counter() - start) * 1000)
            span.set_attribute("generator.cases_created", len(public_ids))
            await self._finalize(
                run,
                workspace_id,
                user_id,
                public_ids=public_ids,
                duration_ms=duration_ms,
                action="generator.crawler.completed",
            )
            await self._session.commit()

            yield GeneratorSseEvent(
                kind="complete",
                data={
                    "generator_run_id": run_id,
                    "target_suite_id": request.target_suite_id,
                    "cases_created": len(public_ids),
                    "public_ids": public_ids,
                    "duration_ms": duration_ms,
                },
            )

    # ------------------------------------------------------------------

    async def run_prd(
        self,
        workspace_id: str,
        user_id: str,
        request: PrdGenerateRequest,
        *,
        credential: ResolvedCredential,
        model: str,
    ) -> AsyncIterator[GeneratorSseEvent]:
        """把 LLM 驱动的 PRD 生成以 SSE 流式发出（M3-6）。

                先校验测试集在作用域内（任何流字节之前就 404），然后
                经 :class:`PrdGenerator` 驱动 GENERATION 图。持久化一个
                :class:`AgentSession`（可复现性 + 成本汇总，M3-5/M3-14）与一个
                ``GeneratorRun``（来源追溯），每份草稿一个 DRAFT 用例，并流式发送
                ``progress`` → ``case`` → ``complete``（或单条 ``error``）。

                调用方从工作区活跃的 ``LLMConfig`` 解析 ``provider_name`` / ``model`` / 密钥 / base_url；
                没有活跃配置才是真正的层级门禁，由路由在
                本方法运行前拒绝（409）。
        """
        if not await self.suite_in_scope(request.target_suite_id, workspace_id):
            raise SuiteNotInWorkspaceError(request.target_suite_id)

        with tracer.start_as_current_span("generator.prd") as span:
            span.set_attribute("generator.source", "prd")
            span.set_attribute("workspace.id", workspace_id)
            span.set_attribute("llm.provider", credential.provider)
            span.set_attribute("llm.model", model)
            start = time.perf_counter()

            # 可复现性：钉住确切的提示词内容哈希（M3-5）。``ensure``
            # 是幂等的——每个 (name, version) 的首次 PRD 执行插入该行。
            prompt_content, prompt_row = await resolve_and_pin(
                self._session, workspace_id=workspace_id, prompt_name="generate-from-prd"
            )

            agent_repo = AgentSessionRepo(self._session)
            agent_session = await agent_repo.create(
                AgentSessionCreate(
                    workspace_id=workspace_id,
                    kind=AgentSessionKind.GENERATION,
                    model_id=model,
                    provider=credential.provider,
                    user_id=self._as_user_uuid(user_id),
                    prompt_version_id=prompt_row.id,
                    seed=request.seed,
                    temperature=0.2,
                    metadata_json={
                        "source": "prd",
                        "target_suite_id": request.target_suite_id,
                        "default_target_kind": request.default_target_kind.value,
                    },
                )
            )

            run = GeneratorRun(
                workspace_id=workspace_id,
                source="prd",
                input_meta_json={
                    "target_suite_id": request.target_suite_id,
                    "prd_chars": len(request.prd_text),
                    "default_target_kind": request.default_target_kind.value,
                    "seed": request.seed,
                    "agent_session_id": agent_session.id,
                },
                output_case_ids_json=[],
                created_by_user_id=self._as_user_uuid(user_id),
            )
            self._session.add(run)
            await self._session.flush()
            run_id = run.id

            yield GeneratorSseEvent(
                kind="progress",
                data={
                    "phase": "drafting",
                    "generator_run_id": run_id,
                    "agent_session_id": agent_session.id,
                },
            )

            provider = provider_for_credential(credential)
            generator = PrdGenerator(
                provider,
                model=model,
                default_target_kind=request.default_target_kind,
                prompt_override=prompt_content,
            )
            result = await generator.run(
                request.prd_text, seed=request.seed, max_cases=request.max_cases
            )
            coverage = asdict(result.coverage)
            run.input_meta_json = {**run.input_meta_json, "coverage": coverage}
            agent_session.metadata_json = {
                **(agent_session.metadata_json or {}),
                "coverage": coverage,
            }
            span.set_attribute("generator.prd.attempts", result.coverage.attempts)
            span.set_attribute("generator.prd.coverage", result.coverage.status)

            if result.error:
                span.set_attribute("generator.error", result.error)
                usage = result.usage
                await agent_repo.complete(
                    agent_session.id,
                    status="error",
                    cost_usd=Decimal(str(usage.cost_usd)) if usage else None,
                    tokens_in=usage.tokens_in if usage else 0,
                    tokens_out=usage.tokens_out if usage else 0,
                )
                await self._finalize(
                    run,
                    workspace_id,
                    user_id,
                    public_ids=[],
                    duration_ms=int((time.perf_counter() - start) * 1000),
                    action="generator.prd.failed",
                )
                await self._session.commit()
                yield GeneratorSseEvent(
                    kind="error",
                    data={
                        "code": "GENERATION_FAILED",
                        "reason": result.error,
                        "coverage": coverage,
                        "message": _error_message(result.error, result.error)
                        + (f" {result.error_path}" if result.error_path else ""),
                    },
                )
                return

            incomplete = result.coverage.status == "incomplete"
            public_ids: list[str] = []
            for draft in result.drafts:
                draft.generated_from.update(
                    generator_run_id=run_id,
                    coverage_status=result.coverage.status,
                    review_required=True,
                )
                public_id = await self._persist_case(
                    draft,
                    suite_id=request.target_suite_id,
                    workspace_id=workspace_id,
                    generated_by="prd-generator",
                )
                public_ids.append(public_id)
                yield GeneratorSseEvent(
                    kind="case",
                    data={
                        "public_id": public_id,
                        "name": draft.name,
                        "case_kind": draft.generated_from.get("case_kind"),
                        "tags": draft.tags,
                    },
                )

            usage = result.usage
            duration_ms = int((time.perf_counter() - start) * 1000)
            span.set_attribute("generator.cases_created", len(public_ids))
            await agent_repo.complete(
                agent_session.id,
                status="incomplete" if incomplete else "completed",
                cost_usd=Decimal(str(usage.cost_usd)) if usage else None,
                tokens_in=usage.tokens_in if usage else 0,
                tokens_out=usage.tokens_out if usage else 0,
            )
            await self._finalize(
                run,
                workspace_id,
                user_id,
                public_ids=public_ids,
                duration_ms=duration_ms,
                action="generator.prd.incomplete" if incomplete else "generator.prd.completed",
            )
            await self._session.commit()

            summary: dict[str, object] = {
                "generator_run_id": run_id,
                "agent_session_id": agent_session.id,
                "target_suite_id": request.target_suite_id,
                "cases_created": len(public_ids),
                "public_ids": public_ids,
                "duration_ms": duration_ms,
                "tokens_in": usage.tokens_in if usage else 0,
                "tokens_out": usage.tokens_out if usage else 0,
                "cost_usd": float(usage.cost_usd) if usage else 0.0,
                "coverage": coverage,
            }
            if incomplete:
                summary.update(
                    code="PRD_COVERAGE_INCOMPLETE",
                    reason=result.coverage.repair_error or "MISSING_ASSERTIONS",
                    message=(
                        f"已保存 {len(public_ids)} 条草稿，仍有 {len(result.coverage.missing)} 项"
                        "缺少可核对的断言。请检查已保存的草稿，只补充缺项。"
                    ),
                )
                yield GeneratorSseEvent(kind="error", data=summary)
                return
            yield GeneratorSseEvent(kind="complete", data=summary)

    # ------------------------------------------------------------------

    async def run_url_semantic(
        self,
        workspace_id: str,
        user_id: str,
        request: UrlSemanticGenerateRequest,
        *,
        credential: ResolvedCredential,
        model: str,
    ) -> AsyncIterator[GeneratorSseEvent]:
        """把 LLM 语义 URL 生成以 SSE 流式发出（M3-7）。

                把 ``request.intent`` 分解为 ``request.url`` 上的 FE_WEB 旅程用例
                （playwright-mcp，代理化）。持久化 ``AgentSession``（可复现 + 成本）与
                ``GeneratorRun``（source=url_semantic）；每个旅程一个 DRAFT 用例。
        """
        if not await self.suite_in_scope(request.target_suite_id, workspace_id):
            raise SuiteNotInWorkspaceError(request.target_suite_id)

        with tracer.start_as_current_span("generator.url_semantic") as span:
            span.set_attribute("generator.source", "url_semantic")
            span.set_attribute("workspace.id", workspace_id)
            start = time.perf_counter()

            prompt_content, prompt_row = await resolve_and_pin(
                self._session, workspace_id=workspace_id, prompt_name="generate-url-semantic"
            )
            agent_repo = AgentSessionRepo(self._session)
            agent_session = await agent_repo.create(
                AgentSessionCreate(
                    workspace_id=workspace_id,
                    kind=AgentSessionKind.GENERATION,
                    model_id=model,
                    provider=credential.provider,
                    user_id=self._as_user_uuid(user_id),
                    prompt_version_id=prompt_row.id,
                    seed=request.seed,
                    temperature=0.2,
                    metadata_json={
                        "source": "url-semantic",
                        "url": request.url,
                        "intent": request.intent,
                        "target_suite_id": request.target_suite_id,
                    },
                )
            )

            run = GeneratorRun(
                workspace_id=workspace_id,
                source="url_semantic",
                input_meta_json={
                    "target_suite_id": request.target_suite_id,
                    "url": request.url,
                    "intent": request.intent,
                    "seed": request.seed,
                    "agent_session_id": agent_session.id,
                },
                output_case_ids_json=[],
                created_by_user_id=self._as_user_uuid(user_id),
            )
            self._session.add(run)
            await self._session.flush()
            run_id = run.id

            yield GeneratorSseEvent(
                kind="progress",
                data={
                    "phase": "interpreting",
                    "generator_run_id": run_id,
                    "agent_session_id": agent_session.id,
                },
            )

            provider = provider_for_credential(credential)
            generator = UrlSemanticGenerator(provider, model=model, prompt_override=prompt_content)
            result = await generator.run(
                request.url, request.intent, seed=request.seed, max_cases=request.max_cases
            )

            if result.error:
                span.set_attribute("generator.error", result.error)
                await agent_repo.complete(agent_session.id, status="error")
                await self._finalize(
                    run,
                    workspace_id,
                    user_id,
                    public_ids=[],
                    duration_ms=0,
                    action="generator.url_semantic.completed",
                )
                await self._session.commit()
                yield GeneratorSseEvent(
                    kind="error",
                    data={
                        "code": result.error,
                        "message": _error_message(result.error, "could not interpret intent"),
                    },
                )
                return

            public_ids: list[str] = []
            for draft in result.drafts:
                public_id = await self._persist_case(
                    draft,
                    suite_id=request.target_suite_id,
                    workspace_id=workspace_id,
                    generated_by="url-semantic-generator",
                )
                public_ids.append(public_id)
                yield GeneratorSseEvent(
                    kind="case",
                    data={
                        "public_id": public_id,
                        "name": draft.name,
                        "case_kind": draft.generated_from.get("case_kind"),
                        "tags": draft.tags,
                    },
                )

            usage = result.usage
            duration_ms = int((time.perf_counter() - start) * 1000)
            span.set_attribute("generator.cases_created", len(public_ids))
            await agent_repo.complete(
                agent_session.id,
                cost_usd=Decimal(str(usage.cost_usd)) if usage else None,
                tokens_in=usage.tokens_in if usage else 0,
                tokens_out=usage.tokens_out if usage else 0,
            )
            await self._finalize(
                run,
                workspace_id,
                user_id,
                public_ids=public_ids,
                duration_ms=duration_ms,
                action="generator.url_semantic.completed",
            )
            await self._session.commit()

            yield GeneratorSseEvent(
                kind="complete",
                data={
                    "generator_run_id": run_id,
                    "agent_session_id": agent_session.id,
                    "target_suite_id": request.target_suite_id,
                    "cases_created": len(public_ids),
                    "public_ids": public_ids,
                    "duration_ms": duration_ms,
                },
            )

    # ------------------------------------------------------------------

    async def run_mcp_discovery(
        self,
        workspace_id: str,
        user_id: str,
        request: McpDiscoveryGenerateRequest,
        *,
        credential: ResolvedCredential,
        model: str,
        mcp_provider_name: str,
        mcp_target_kind: TargetKind,
        mcp_tools: list[dict[str, object]],
    ) -> AsyncIterator[GeneratorSseEvent]:
        """把 LLM MCP 工具发现生成以 SSE 流式发出（M3-9）。

                路由解析 LLM（``provider_name``/``model``/密钥）**以及**
                目标 MCP 服务商（其名称、``target_kind`` 与已持久化的工具
                目录）。目录为空会产生 ``error`` 帧（先重跑发现）；
                否则每个提议的契约持久化一个 DRAFT 用例。
        """
        if not await self.suite_in_scope(request.target_suite_id, workspace_id):
            raise SuiteNotInWorkspaceError(request.target_suite_id)

        with tracer.start_as_current_span("generator.mcp_discovery") as span:
            span.set_attribute("generator.source", "mcp_discovery")
            span.set_attribute("workspace.id", workspace_id)
            span.set_attribute("mcp.provider", mcp_provider_name)
            start = time.perf_counter()

            prompt_content, prompt_row = await resolve_and_pin(
                self._session, workspace_id=workspace_id, prompt_name="discover-mcp-cases"
            )
            agent_repo = AgentSessionRepo(self._session)
            agent_session = await agent_repo.create(
                AgentSessionCreate(
                    workspace_id=workspace_id,
                    kind=AgentSessionKind.GENERATION,
                    model_id=model,
                    provider=credential.provider,
                    user_id=self._as_user_uuid(user_id),
                    prompt_version_id=prompt_row.id,
                    seed=request.seed,
                    temperature=0.2,
                    metadata_json={
                        "source": "mcp-discovery",
                        "mcp_provider": mcp_provider_name,
                        "target_suite_id": request.target_suite_id,
                    },
                )
            )

            run = GeneratorRun(
                workspace_id=workspace_id,
                source="mcp_discovery",
                input_meta_json={
                    "target_suite_id": request.target_suite_id,
                    "mcp_provider_id": request.mcp_provider_id,
                    "mcp_provider": mcp_provider_name,
                    "tool_count": len(mcp_tools),
                    "agent_session_id": agent_session.id,
                },
                output_case_ids_json=[],
                created_by_user_id=self._as_user_uuid(user_id),
            )
            self._session.add(run)
            await self._session.flush()
            run_id = run.id

            yield GeneratorSseEvent(
                kind="progress",
                data={
                    "phase": "exploring",
                    "generator_run_id": run_id,
                    "agent_session_id": agent_session.id,
                    "tool_count": len(mcp_tools),
                },
            )

            provider = provider_for_credential(credential)
            generator = McpDiscoveryGenerator(provider, model=model, prompt_override=prompt_content)
            result = await generator.run(
                mcp_tools,
                target_kind=mcp_target_kind,
                mcp_provider_name=mcp_provider_name,
                seed=request.seed,
                max_cases=request.max_cases,
            )

            if result.error:
                span.set_attribute("generator.error", result.error)
                await agent_repo.complete(agent_session.id, status="error")
                await self._finalize(
                    run,
                    workspace_id,
                    user_id,
                    public_ids=[],
                    duration_ms=0,
                    action="generator.mcp_discovery.completed",
                )
                await self._session.commit()
                yield GeneratorSseEvent(
                    kind="error",
                    data={
                        "code": result.error,
                        "message": _error_message(result.error, "no testable tools in catalog"),
                    },
                )
                return

            public_ids: list[str] = []
            for draft in result.drafts:
                public_id = await self._persist_case(
                    draft,
                    suite_id=request.target_suite_id,
                    workspace_id=workspace_id,
                    generated_by="mcp-discovery-generator",
                )
                public_ids.append(public_id)
                yield GeneratorSseEvent(
                    kind="case",
                    data={
                        "public_id": public_id,
                        "name": draft.name,
                        "case_kind": draft.generated_from.get("case_kind"),
                        "tags": draft.tags,
                    },
                )

            usage = result.usage
            duration_ms = int((time.perf_counter() - start) * 1000)
            span.set_attribute("generator.cases_created", len(public_ids))
            await agent_repo.complete(
                agent_session.id,
                cost_usd=Decimal(str(usage.cost_usd)) if usage else None,
                tokens_in=usage.tokens_in if usage else 0,
                tokens_out=usage.tokens_out if usage else 0,
            )
            await self._finalize(
                run,
                workspace_id,
                user_id,
                public_ids=public_ids,
                duration_ms=duration_ms,
                action="generator.mcp_discovery.completed",
            )
            await self._session.commit()

            yield GeneratorSseEvent(
                kind="complete",
                data={
                    "generator_run_id": run_id,
                    "agent_session_id": agent_session.id,
                    "target_suite_id": request.target_suite_id,
                    "cases_created": len(public_ids),
                    "public_ids": public_ids,
                    "duration_ms": duration_ms,
                },
            )

    # ------------------------------------------------------------------

    async def persist_recorder_case(
        self, draft: TestCaseDraft, *, suite_id: str, workspace_id: str
    ) -> str:
        """持久化录制器产出的草稿并返回其内部用例 id。

                供录制器 finalize 端点使用：它需要内部 id（而非
                公开 id）来写入 ``recorder_sessions.finalized_case_id``（指向
                ``test_cases.id`` 的外键）。镜像 :meth:`_persist_case` 但返回 ``case.id``。
        """
        case = TestCase(
            workspace_id=workspace_id,
            suite_id=suite_id,
            name=draft.name,
            title=derive_title(draft.name),
            slug=derive_slug(draft.name),
            description=draft.description,
            status=CaseStatus.DRAFT,
            priority=draft.priority,
            source=draft.source,
            generated_by="recorder",
            generated_from=draft.generated_from,
        )
        set_workspace_id(case, workspace_id)
        self._session.add(case)
        await self._session.flush()

        for step in draft.steps:
            self._session.add(
                TestStep(
                    case_id=case.id,
                    order=step.order,
                    action=step.action,
                    expected=step.expected,
                    code=step.code,
                    data=step.data,
                    mcp_provider=step.mcp_provider,
                    target_kind=step.target_kind,
                )
            )

        seen: set[str] = set()
        for tag in draft.tags:
            if tag in seen:
                continue
            seen.add(tag)
            self._session.add(CaseTag(case_id=case.id, tag=tag))

        await self._session.flush()
        return case.id

    async def _persist_case(
        self,
        draft: TestCaseDraft,
        *,
        suite_id: str,
        workspace_id: str,
        generated_by: str = "openapi-generator",
    ) -> str:
        """把一份草稿持久化为 DRAFT :class:`TestCase` + 步骤 + 标签。

                镜像 :class:`TestCaseService.create` 的写入路径（public_id 经
                ``before_insert`` 监听器、步骤按声明顺序、标签行），使
                生成的用例除 ``source=MCP`` + ``generated_from`` 来源信息之外，
                与手写用例无法区分。
        """
        case = TestCase(
            workspace_id=workspace_id,
            suite_id=suite_id,
            name=draft.name,
            title=derive_title(draft.name),
            slug=derive_slug(draft.name),
            description=draft.description,
            status=CaseStatus.DRAFT,
            priority=draft.priority,
            source=draft.source,
            generated_by=generated_by,
            generated_from=draft.generated_from,
        )
        set_workspace_id(case, workspace_id)
        self._session.add(case)
        await self._session.flush()

        for step in draft.steps:
            self._session.add(
                TestStep(
                    case_id=case.id,
                    order=step.order,
                    action=step.action,
                    expected=step.expected,
                    code=step.code,
                    data=step.data,
                    mcp_provider=step.mcp_provider,
                    target_kind=step.target_kind,
                )
            )

        seen: set[str] = set()
        for tag in draft.tags:
            if tag in seen:
                continue
            seen.add(tag)
            self._session.add(CaseTag(case_id=case.id, tag=tag))

        await self._session.flush()
        return case.public_id

    async def _finalize(
        self,
        run: GeneratorRun,
        workspace_id: str,
        user_id: str,
        *,
        public_ids: list[str],
        duration_ms: int,
        action: str = "generator.openapi.completed",
    ) -> None:
        run.output_case_ids_json = public_ids
        run.duration_ms = duration_ms
        await self._session.flush()
        await write_audit(
            self._session,
            workspace_id=workspace_id,
            user_id=user_id,
            action=action,
            resource_type="generator_run",
            resource_id=run.id,
            metadata={
                "casesCreated": len(public_ids),
                "publicIds": public_ids,
                "durationMs": duration_ms,
            },
        )
