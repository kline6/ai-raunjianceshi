"""基于规则的缺陷自动登记器（M1d-10）。

当执行器步骤失败（``StepOutcome.FAIL``）时，执行器的
:func:`divine_runner.handlers.step_handler.on_run_step_failed` 调用
:meth:`DefectAutoFiler.file_for_failed_step`，它会：

1. 从数据库载入 ``RunStep`` + 父 ``Run`` + 来源 ``TestCase``。
2. 经 :class:`DefectCategorizer` 归类失败——一个对 ``stderr`` + ``stdout`` + 断言消息
   做确定性正则匹配的匹配器，返回 :class:`DiagnosisKind` 之一
   （``INFRA`` / ``FLAKE`` / ``REGRESSION`` / ``SPEC_DRIFT`` / ``MANUAL_TRIAGE`` 回退）。
3. 经 :data:`_SEVERITY_BY_PRIORITY` 把测试用例 ``Priority`` 映射为缺陷 ``Severity``
   （P0→CRITICAL、P1→HIGH、P2→MEDIUM、P3→LOW）。
4. 以 ``created_by='system'`` 插入缺陷。去重由
   ``uq_defects_auto_dedup`` 部分唯一索引（修订
   ``0021_m1d_06_defect_dedup``）在 ``(run_id, test_case_id) WHERE
   created_by = 'system'`` 上强制——对同一 ``(run, case)`` 的第二次调用
   会触发 :class:`IntegrityError`，登记器捕获它并返回
   ``None``。该部分谓词把约束限定在仅 ``system``
   登记的行上，因此 QA 仍可手工在同一失败上
   追记缺陷。
5. 写一条 ``defect.auto_filed`` 审计行，在元数据中携带选定的 ``kind`` +
   ``severity``。
6. 在 ``workspace:<wsId>`` Redis 频道上**恰好一次**发布 ``defect.created`` 事件
   （只在成功分支；去重分支静默，因为最初的创建
   已经广播过）。
7. 为工作区中每个活跃的 issue 跟踪器集成入队一个 ARQ ``file_external_issue`` 作业
   （M1d-12..14 交付适配器；本登记器只负责入队）。
8. 为工作区中每个活跃 Slack 集成入队一个 ARQ ``send_slack_notification`` 作业
   （M1d-15 交付适配器；同一模式）。

自动登记器是**唯一**写入 ``created_by='system'`` 的路径；
人工登记的缺陷（M1d-9 端点）总是把操作者的 ``user_id``
字符串作为该值。

M3 会在同一 Protocol 背后把 :class:`DefectCategorizer` 换成 LLM 支持的实现；
其余接口面保持不变。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NamedTuple, Protocol

import structlog
from divine_db.audit import write_audit
from divine_db.models.case import TestCase
from divine_db.models.defect import Defect
from divine_db.models.integration import Integration
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run, RunStep
from divine_db.public_id import set_workspace_id
from divine_db.repositories.defects import DefectRepo
from divine_shared.domain.enums import (
    DefectStatus,
    DiagnosisKind,
    IntegrationKind,
    Priority,
    Severity,
)
from sqlalchemy.exc import IntegrityError

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger(__name__)


class LlmDiagnosis(NamedTuple):
    """LLM 诊断结果（M3-11）——存在时取代正则分桶。"""

    kind: DiagnosisKind
    confidence: float
    text: str


# 把失败步骤的 ``evidence`` 数据块解析为 :class:`LlmDiagnosis`，或
# 未配置 LLM / 调用失败时返回 ``None``（此时正则回退生效）。
# 执行器装配 :func:`build_llm_diagnoser`；测试传桩或 ``None``。
DefectDiagnoser = Callable[["AsyncSession", str, str], Awaitable["LlmDiagnosis | None"]]


# ---------------------------------------------------------------------------
# 分类器
# ---------------------------------------------------------------------------


# 有序的 ``(pattern, kind)`` 对列表。第一个匹配拼接后的
# ``stderr`` + ``stdout`` + 断言消息的模式胜出。顺序
# 是关键——INFRA 在 FLAKE 之前，否则「ECONNREFUSED」可能被
# 误判为超时；REGRESSION 在 SPEC_DRIFT 之前，因为
# 「expected N got M」既适用于 API 状态不匹配也适用于 JSON 路径
# 不匹配，但前者是更常见（也更可操作）的桶。
_RULES: Final[tuple[tuple[re.Pattern[str], DiagnosisKind], ...]] = (
    (
        re.compile(
            r"(llm_not_ready|target_unreachable|cannot connect to|err_name_not_resolved|"
            r"err_connection_refused|econnrefused|connection refused|"
            r"503 service unavailable|5\d\d.*db|database is starting up|"
            r"no route to host|network is unreachable)",
            re.IGNORECASE,
        ),
        DiagnosisKind.INFRA,
    ),
    (
        re.compile(
            r"(timeout|timed?\s*out|exceeded.*deadline|intermittent|flaky|retry)",
            re.IGNORECASE,
        ),
        DiagnosisKind.FLAKE,
    ),
    (
        re.compile(
            r"(expected\s+.*\s+(got|but got|to be)|status\s+\d+\s*!=\s*\d+|"
            r"response code mismatch|assertion\s*error)",
            re.IGNORECASE,
        ),
        DiagnosisKind.REGRESSION,
    ),
    (
        re.compile(
            r"(jsonpath.*no match|header.*missing|schema.*mismatch|"
            r"missing field|unexpected key|selector\s+.*\s+not found)",
            re.IGNORECASE,
        ),
        DiagnosisKind.SPEC_DRIFT,
    ),
)


# 系统登记缺陷的 Priority → Severity 映射。测试用例作者
# 在用例行上钉住业务优先级；我们把它抬到自动登记的
# 缺陷上，使工作区就绪度仪表盘（M1d-26）按 QA 已
# 策划好的同一旋钮对失败分桶。
_SEVERITY_BY_PRIORITY: Final[dict[Priority, Severity]] = {
    Priority.P0: Severity.CRITICAL,
    Priority.P1: Severity.HIGH,
    Priority.P2: Severity.MEDIUM,
    Priority.P3: Severity.LOW,
}


class DefectCategorizer:
    """:class:`DefectAutoFiler` 使用的纯正则分类器。

        无状态——可安全地在整个执行器进程内共享一个实例。
        分类顺序与 :data:`_RULES` 一致，因此新增规则意味着
        在正确优先级位置插入一个元组。
    """

    def categorize(
        self,
        *,
        stderr: str,
        stdout: str,
        assertion_message: str | None,
    ) -> DiagnosisKind:
        """返回第一个匹配的 :class:`DiagnosisKind`，否则 MANUAL_TRIAGE。

                三个输入以换行拼接，使跨频道才出现的模式
                （例如断言消息说 ``timeout`` 而 ``stderr`` 为空）
                仍能匹配。空 / None 输入变为空串——正则引擎能干净处理。
        """
        blob = "\n".join(
            part for part in (stderr or "", stdout or "", assertion_message or "") if part
        )
        for pattern, kind in _RULES:
            if pattern.search(blob):
                return kind
        return DiagnosisKind.MANUAL_TRIAGE


def severity_for_priority(priority: Priority | None) -> Severity:
    """把用例 ``priority`` 抬到缺陷 ``severity`` 轴上。

        用例未钉优先级时默认 MEDIUM——schema
        默认 ``P2``，因此这里只在测试通过遗留迁移显式置空时
        才触发。
    """
    if priority is None:
        return Severity.MEDIUM
    return _SEVERITY_BY_PRIORITY.get(priority, Severity.MEDIUM)


# ---------------------------------------------------------------------------
# 结果信封
# ---------------------------------------------------------------------------


class CategorizedDefect(NamedTuple):
    """:class:`DefectAutoFiler` 从失败步骤投射出的形状。

        保持为 :class:`NamedTuple`（而非 dataclass），使它干净地
        嵌入执行器已有的可观测性 span，而不拖入
        Pydantic 依赖。
    """

    title: str
    description: str
    severity: Severity
    diagnosis_kind: DiagnosisKind
    labels: list[str]
    metadata: dict[str, object]
    # M3-11：仅 LLM 路径填充；None 保持正则路径的形状。
    confidence: float | None = None
    diagnosis_text: str | None = None


# ---------------------------------------------------------------------------
# 自动登记器
# ---------------------------------------------------------------------------


class _ArqEnqueueCapable(Protocol):
    """我们所需的 :class:`arq.connections.ArqRedis` :meth:`enqueue_job` 子集。

        声明为 Protocol，使测试可传一个只记录
        ``(name, args, kwargs)`` 元组的记录器——无需安装 ARQ 即可对
        登记器做单元测试。
    """

    async def enqueue_job(
        self,
        name: str,
        *args: object,
        **kwargs: object,
    ) -> object: ...


class _PublishCapable(Protocol):
    """最小 Redis 发布接口（与执行器的 ``_Publisher`` 一致）。"""

    async def publish(self, channel: str, message: str | bytes) -> int: ...


@dataclass
class DefectAutoFiler:
    """把失败的 ``RunStep`` 转成 ``defects`` 行的服务。

        每个执行器进程构造一次——传入的依赖
        （会话工厂、redis 发布器、ARQ 池、分类器）都是
        长生命周期的。每次调用 :meth:`file_for_failed_step` 都开启自己的
        短生命周期会话，从而保持 SQLAlchemy 并发安全的语义。
    """

    session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]]
    publisher: _PublishCapable | None
    arq_pool: _ArqEnqueueCapable | None
    categorizer: DefectCategorizer
    # M3-11：可选 LLM 诊断器。None → 纯正则回退。
    diagnoser: DefectDiagnoser | None = None

    async def file_for_failed_step(self, run_step_id: str) -> Defect | None:
        """为一个失败的 ``RunStep`` 登记一条缺陷（重试时幂等）。

                返回插入的 :class:`Defect` 行，或在下列情况返回 ``None``：

                * ``run_step_id`` 不存在或实际上并非 FAIL，
                * 父 ``Run`` / ``TestCase`` / ``Project`` 链缺失，
                * 部分唯一索引触发（别人已为
                  ``(run_id, test_case_id, created_by='system')`` 登记过）。

                本函数**绝不**向调用方抛异常——每种失败模式
                都被吸收为结构化日志 + ``None`` 返回，使执行器即使
                缺陷管道降级也能保持执行记录干净。
        """
        try:
            return await self._file_impl(run_step_id)
        except Exception as exc:  # pragma: no cover —— 兜底安全
            log.exception(
                "defect.auto_filer.error",
                run_step_id=run_step_id,
                error=str(exc),
            )
            return None

    async def _file_impl(self, run_step_id: str) -> Defect | None:
        """热路径。与包装器分开，使包装器保持平凡。"""
        async with self.session_factory() as session:
            run_step = await session.get(RunStep, run_step_id)
            if run_step is None:
                log.info("defect.auto_filer.missing_run_step", run_step_id=run_step_id)
                return None

            run = await session.get(Run, run_step.run_id)
            if run is None:
                log.info("defect.auto_filer.missing_run", run_step_id=run_step_id)
                return None

            case = await session.get(TestCase, run_step.case_id)
            if case is None:
                log.info("defect.auto_filer.missing_case", run_step_id=run_step_id)
                return None

            # 经 测试集 → 项目 链查工作区。我们这样做
            # 走 ``session.get``（不用 join），因为该链最多
            # 两跳，且这些行因执行查询已在
            # 缓冲区中保持热态。
            suite = await session.get(Suite, case.suite_id)
            if suite is None:
                log.info("defect.auto_filer.missing_suite", run_step_id=run_step_id)
                return None
            project = await session.get(Project, suite.project_id)
            if project is None:
                log.info("defect.auto_filer.missing_project", run_step_id=run_step_id)
                return None
            workspace_id = project.workspace_id
            if workspace_id is None:
                log.info("defect.auto_filer.no_workspace", run_step_id=run_step_id)
                return None

            # SQLite 本地建表未运行安装部分唯一索引的迁移。
            # 重放时先查重以免重复调用模型。既有记录不变。
            run_id, case_id = run.id, case.id
            local_repo = (
                DefectRepo(session)
                if session.bind is not None and session.bind.dialect.name == "sqlite"
                else None
            )
            if local_repo is not None and await local_repo.has_auto_filed(run_id, case_id):
                return None

            # M3-11：接入并配置了 LLM 时，对失败分类
            # （REGRESSION / FLAKE / INFRA / SPEC_DRIFT / MANUAL_TRIAGE +
            # 置信度 + 根因）。任何失败都回退到正则
            # 分桶，使缺陷仍能登记（ZERO-first）。
            llm_diag: LlmDiagnosis | None = None
            if self.diagnoser is not None:
                try:
                    llm_diag = await self.diagnoser(
                        session, workspace_id, _assemble_evidence(run_step, case)
                    )
                except Exception as exc:  # pragma: no cover —— 已记录、已吞掉
                    log.warning(
                        "defect.auto_filer.diagnose_skip",
                        run_step_id=run_step_id,
                        reason=str(exc),
                    )

            categorized = self._categorize_for_step(
                run_step=run_step,
                case=case,
                llm=llm_diag,
            )

            defect = Defect(
                workspace_id=workspace_id,
                test_case_id=case.id,
                run_id=run.id,
                title=categorized.title,
                description=categorized.description,
                severity=categorized.severity,
                status=DefectStatus.OPEN,
                agent_diagnosis_kind=categorized.diagnosis_kind,
                agent_confidence=categorized.confidence,
                agent_diagnosis=categorized.diagnosis_text,
                created_by="system",
                stack_trace=run_step.error_message,
            )
            set_workspace_id(defect, workspace_id)
            session.add(defect)
            try:
                await session.flush()
            except IntegrityError as exc:
                # ``uq_defects_auto_dedup`` 部分唯一索引触发——本登记器的
                # 另一次调用（或执行器重试）已为该 (run, case)
                # 登记了标准系统缺陷。回滚
                # 会话，使进行中的事务保持可用，并
                # 返回 ``None``，使调用方按空转处理。
                await session.rollback()
                log.info(
                    "defect.auto_filer.dedup",
                    run_id=run_id,
                    test_case_id=case_id,
                    reason=str(exc.orig) if exc.orig else "unique_violation",
                )
                return None

            # SQLite 同时只允许一个写事务。flush 后在写锁内复查以覆盖
            # 两个任务同时通过预查的情况。重放仅回滚本次插入。
            if local_repo is not None and await local_repo.has_auto_filed(
                run_id, case_id, exclude_id=defect.id
            ):
                await session.rollback()
                return None

            await write_audit(
                session,
                workspace_id=workspace_id,
                user_id=None,
                action="defect.auto_filed",
                resource_type="defect",
                resource_id=defect.id,
                metadata={
                    "kind": categorized.diagnosis_kind.value,
                    "severity": categorized.severity.value,
                    "diagnosis_source": "ai" if llm_diag is not None else "rule-based",
                    "confidence": categorized.confidence,
                    "run_id": run.id,
                    "test_case_id": case.id,
                    "run_step_id": run_step.id,
                },
            )

            # 提交**之前**对集成做快照，使我们能在
            # 事务之外入队（避免在整个
            # ARQ 入队往返期间占着数据库连接）。
            issue_tracker_ints, slack_ints = await _load_active_integrations(session, workspace_id)

            await session.commit()
            # 从已提交的行刷新，使 public_id（由
            # ``before_insert`` 监听器分配）反映在返回的
            # 对象上。``refresh`` 发出单条 SELECT。
            await session.refresh(defect)

        # ---- 提交后的副作用 ----------------------------------
        await self._publish_defect_created(defect, workspace_id)
        await self._enqueue_external_issue_jobs(defect.id, issue_tracker_ints)
        await self._enqueue_slack_jobs(defect.id, slack_ints)

        return defect

    # ------------------------------------------------------------------
    # 辅助函数
    # ------------------------------------------------------------------

    def _categorize_for_step(
        self, *, run_step: RunStep, case: TestCase, llm: LlmDiagnosis | None = None
    ) -> CategorizedDefect:
        """把失败的 ``RunStep`` 投射为 :class:`CategorizedDefect`。

                存在 LLM 诊断（``llm``）时使用它——其 ``kind`` +
                ``confidence`` + 根因文本——否则用确定性正则
                分桶。描述按模板生成：``[Auto]`` 前缀、用例公开 id、
                诊断（+ 来源）、以及 ``stderr`` 前 200 字符，使
                运营者无需滚动完整步骤日志即可获得可操作上下文。
        """
        if llm is not None:
            kind = llm.kind
            confidence: float | None = llm.confidence
            diagnosis_text: str | None = llm.text
            source = "ai"
        else:
            kind = self.categorizer.categorize(
                stderr=run_step.stderr or "",
                stdout=run_step.stdout or "",
                assertion_message=run_step.error_message,
            )
            confidence = None
            diagnosis_text = None
            source = "rule-based"

        severity = severity_for_priority(case.priority)
        title = f"[Auto] {case.public_id} failed: {kind.value}"
        stderr_excerpt = (run_step.stderr or "")[:200]
        error_excerpt = (run_step.error_message or "")[:200]
        description_lines = [
            f"Automatic defect filed by runner after step {run_step.step_order} failed.",
            f"Test case: {case.public_id} — {case.name}",
            f"Diagnosis ({source}): {kind.value}"
            + (f" (confidence {confidence:.2f})" if confidence is not None else ""),
            f"Severity (from case priority): {severity.value}",
        ]
        if diagnosis_text:
            description_lines.append(f"Root cause: {diagnosis_text}")
        if error_excerpt:
            description_lines.append(f"Error: {error_excerpt}")
        if stderr_excerpt:
            description_lines.append(f"Stderr (first 200 chars): {stderr_excerpt}")
        description = "\n".join(description_lines)

        metadata: dict[str, object] = {
            "run_step_id": run_step.id,
            "step_order": run_step.step_order,
            "outcome": run_step.outcome.value,
            "diagnosis_source": source,
        }
        if confidence is not None:
            metadata["confidence"] = confidence
        return CategorizedDefect(
            title=title,
            description=description,
            severity=severity,
            diagnosis_kind=kind,
            labels=[f"diagnosis:{kind.value.lower()}", f"severity:{severity.value.lower()}"],
            metadata=metadata,
            confidence=confidence,
            diagnosis_text=diagnosis_text,
        )

    async def _publish_defect_created(self, defect: Defect, workspace_id: str) -> None:
        """成功时恰好广播一次 ``defect.created``。

                尽力而为：瞬时的 redis 失败只记警告，绝不
                冒泡给调用方（缺陷行已提交）。
        """
        if self.publisher is None:
            return
        import json as _json

        payload = _json.dumps(
            {
                "event": "defect.created",
                "data": {
                    "defectId": defect.id,
                    "publicId": defect.public_id,
                    "title": defect.title,
                    "severity": defect.severity.value,
                    "kind": defect.agent_diagnosis_kind.value,
                    "runId": defect.run_id,
                    "testCaseId": defect.test_case_id,
                    "createdBy": defect.created_by,
                },
            }
        )
        try:
            await self.publisher.publish(f"workspace:{workspace_id}", payload)
        except Exception as exc:  # pragma: no cover —— 已记录、已吞掉
            log.warning(
                "defect.auto_filer.publish_skip",
                defect_id=defect.id,
                reason=str(exc),
            )

    async def _enqueue_external_issue_jobs(
        self, defect_id: str, integrations: list[Integration]
    ) -> None:
        """为每个已注册的 issue 跟踪器集成入队 ``file_external_issue``。

                在数据库事务之外完成，使缓慢 / 不可达的 ARQ broker
                永远无法回滚缺陷行。
        """
        if self.arq_pool is None or not integrations:
            return
        for integration in integrations:
            try:
                await self.arq_pool.enqueue_job(
                    "file_external_issue",
                    integration_id=integration.id,
                    defect_id=defect_id,
                )
            except Exception as exc:  # pragma: no cover —— 已记录、已吞掉
                log.warning(
                    "defect.auto_filer.arq_external_skip",
                    defect_id=defect_id,
                    integration_id=integration.id,
                    kind=integration.kind.value,
                    reason=str(exc),
                )

    async def _enqueue_slack_jobs(self, defect_id: str, integrations: list[Integration]) -> None:
        """为每个活跃 Slack 集成入队 ``send_slack_notification``。"""
        if self.arq_pool is None or not integrations:
            return
        for integration in integrations:
            try:
                await self.arq_pool.enqueue_job(
                    "send_slack_notification",
                    integration_id=integration.id,
                    defect_id=defect_id,
                )
            except Exception as exc:  # pragma: no cover —— 已记录、已吞掉
                log.warning(
                    "defect.auto_filer.arq_slack_skip",
                    defect_id=defect_id,
                    integration_id=integration.id,
                    reason=str(exc),
                )


# ---------------------------------------------------------------------------
# LLM 诊断（M3-11）
# ---------------------------------------------------------------------------


def _assemble_evidence(run_step: RunStep, case: TestCase) -> str:
    """构建喂给诊断 LLM 的证据数据块。

        日志 + 断言消息 + 用例身份。有上限，使失控的步骤日志
        无法炸掉提示词预算；更丰富的信号（近期提交、先前执行
        历史）是后续工作。
    """
    parts = [
        f"Test case: {case.public_id} — {case.name}",
        f"Failed step order: {run_step.step_order}",
    ]
    if run_step.error_message:
        parts.append(f"Error / assertion: {run_step.error_message[:1000]}")
    if run_step.stderr:
        parts.append(f"Stderr:\n{run_step.stderr[:2000]}")
    if run_step.stdout:
        parts.append(f"Stdout:\n{run_step.stdout[:2000]}")
    return "\n\n".join(parts)


def build_llm_diagnoser() -> DefectDiagnoser:
    """返回由 DIAGNOSIS 图支持的 :data:`DefectDiagnoser`（M3-11）。

        每次调用解析工作区活跃的 ``LLMConfig``。LLM
        未就绪（缺失或从未校验）的工作区得到 ``None``：不发起模型调用，
        登记器记录其正则分桶。agent 的 import 被推迟到
        闭包内，使导入 api 包永远不会加载 agent 图。
    """

    async def _diagnose(
        session: AsyncSession, workspace_id: str, evidence: str
    ) -> LlmDiagnosis | None:
        from divine_agent.graphs.diagnosis import build_diagnosis_graph
        from divine_db.repositories.llm_configs import LLMConfigRepo

        from divine_api.services.llm_credentials import provider_for_config

        llm = await LLMConfigRepo(session).get_active(workspace_id)
        if llm is None or llm.last_validated_at is None:
            return None
        provider = await provider_for_config(session, llm)
        graph = build_diagnosis_graph(provider)
        state = await graph.ainvoke({"evidence": evidence, "model": llm.model})
        diagnosis = state.get("diagnosis")
        if diagnosis is None:
            return None
        text = diagnosis.root_cause
        if diagnosis.evidence_quote:
            text = f"{text} Evidence: {diagnosis.evidence_quote}"
        if diagnosis.suggested_fix:
            text = f"{text} Suggested fix: {diagnosis.suggested_fix}"
        return LlmDiagnosis(
            kind=DiagnosisKind(diagnosis.category),
            confidence=diagnosis.confidence,
            text=text,
        )

    return _diagnose


# ---------------------------------------------------------------------------
# 集成查询
# ---------------------------------------------------------------------------


# 哪些 IntegrationKind 值是 issue 跟踪器适配器（相对于通知器）。
# 与 ``apps/api/src/divine_api/integrations/base.py`` 中的划分保持一致
# （Issue 跟踪器 Protocol 与通知器 Protocol）。
_ISSUE_TRACKER_KINDS: Final[frozenset[IntegrationKind]] = frozenset(
    {
        IntegrationKind.JIRA,
        IntegrationKind.LINEAR,
        IntegrationKind.GITHUB,
        IntegrationKind.GITLAB,
    }
)


async def _load_active_integrations(
    session: AsyncSession, workspace_id: str
) -> tuple[list[Integration], list[Integration]]:
    """返回过滤为 ``active`` 的 ``(issue_tracker_integrations, slack_integrations)``。

        这种划分让自动登记器的调用点分离（不同的 ARQ 作业
        名 + 适配器 Protocol），且比两次查询更便宜，因为
        对单一结果集做内存分区是 O(n)——n 受每个工作区
        集成数量限制（通常 < 5）。
    """
    from sqlalchemy import select

    stmt = select(Integration).where(
        Integration.workspace_id == workspace_id,
        Integration.status == "active",
    )
    rows = (await session.scalars(stmt)).all()
    issue_trackers: list[Integration] = []
    slack: list[Integration] = []
    for row in rows:
        if row.kind is IntegrationKind.SLACK:
            # Slack 是通知器——只有当配置通过
            # ``default_for_notifications=true`` 显式开启时才入队（前端「在此发送缺陷
            # 通知」复选框会设置它）。缺失该键时默认为
            # True，使遗留种子数据仍然触发。
            cfg = row.config or {}
            if bool(cfg.get("default_for_notifications", True)):
                slack.append(row)
        elif row.kind in _ISSUE_TRACKER_KINDS:
            cfg = row.config or {}
            # 工作区可通过设置 ``default_for_issues=false`` 按集成
            # 选择退出；默认 True 出于与上面 Slack 相同的
            # 向后兼容理由。
            if bool(cfg.get("default_for_issues", True)):
                issue_trackers.append(row)
    return issue_trackers, slack


__all__ = [
    "CategorizedDefect",
    "DefectAutoFiler",
    "DefectCategorizer",
    "LlmDiagnosis",
    "build_llm_diagnoser",
    "severity_for_priority",
]
