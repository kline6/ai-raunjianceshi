"""载入选定用例 + 其最近执行结果/证据，并构建 UAT PDF。

纯组装器之上的薄 IO 层：仓储取用例/测试集/步骤/标签，
以及每个用例最近执行的 RunStep + SCREENSHOT 产物；产物字节经
file_storage 变成 base64 data-URI。确定性强，不用 LLM。
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.run import RunStep
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.suites import SuiteRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_shared.domain.enums import ArtifactKind, StepOutcome

from divine_api.services import file_storage
from divine_api.services.uat_document import (
    CaseInput,
    Locale,
    StepInput,
    UatDocument,
    assemble_document,
)
from divine_api.services.uat_renderer import render_pdf


class UatExportError(Exception):
    """某个选定用例在目标项目/工作区中不存在或不属于它。"""


class UatDocumentService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._cases = TestCaseRepo(session)
        self._suites = SuiteRepo(session)
        self._runs = RunRepo(session)

    async def build_pdf(
        self,
        *,
        project_id: str,
        workspace_id: str,
        case_ids: list[str],
        title: str,
        locale: Locale,
    ) -> bytes:
        cases = await self._cases.list_active_by_ids(case_ids)
        found = {c.id for c in cases}
        missing = [cid for cid in case_ids if cid not in found]
        if missing:
            raise UatExportError(f"unknown case(s): {missing}")

        by_id = {c.id: c for c in cases}
        inputs: list[CaseInput] = []
        for cid in case_ids:  # 保留调用方顺序
            case = by_id[cid]
            if case.workspace_id != workspace_id:
                raise UatExportError(f"case {cid} outside workspace")
            suite = await self._suites.get_active_by_id(case.suite_id)
            if suite is None or suite.project_id != project_id:
                raise UatExportError(f"case {cid} not in project {project_id}")
            steps = await self._cases.get_steps(case.id)
            tags = await self._cases.get_tags(case.id)
            run_steps, evidence = await self._latest_run(
                case.last_run_id, case.id, project_id=project_id, workspace_id=workspace_id
            )
            inputs.append(
                CaseInput(
                    title=case.title,
                    suite_name=suite.name,
                    modul_fitur=tags[0] if tags else suite.name,
                    steps=[
                        StepInput(order=s.order, action=s.action, expected=s.expected)
                        for s in steps
                    ],
                    run_outcomes=[step.outcome for step in run_steps],
                    run_details=[
                        (step.error_message or step.stderr or "") if step.outcome != StepOutcome.PASS else ""
                        for step in run_steps
                    ],
                    evidence=evidence,
                )
            )

        doc: UatDocument = assemble_document(
            title=title,
            locale=locale,
            generated_at=datetime.now(UTC).strftime("%d %b %Y %H:%M UTC"),
            cases=inputs,
        )
        return render_pdf(doc)

    async def _latest_run(
        self, run_id: str | None, case_id: str, *, project_id: str, workspace_id: str
    ) -> tuple[list[RunStep], list[str]]:
        """返回（该用例有序的执行步骤结果、截图的 data-URI）。

                该用例的 ``last_run_id`` 指针**不被信任**：用例可以在项目之间
                移动，而 ``run_steps.case_id`` 没有级联，因此指向的
                执行可能属于另一个项目/工作区。若是如此，我们退化为
                「无执行」（NOT RUN，无证据），而不是嵌入跨边界数据。
        """
        if run_id is None:
            return [], []
        pair = await self._runs.get_with_summary(run_id)
        if pair is None:
            return [], []
        run, _ = pair
        if run.project_id != project_id or run.workspace_id != workspace_id:
            return [], []
        run_steps = [s for s in await self._runs.get_steps(run_id) if s.case_id == case_id]
        run_steps.sort(key=lambda s: s.step_order)
        step_ids = {s.id for s in run_steps}
        # ponytail：按用例载入该执行的全部产物；如果在大规模多用例选择时
        # 性能分析中这成为问题，再按 run_id 分组。
        artifacts = [
            a
            for a in await self._runs.get_artifacts(run_id)
            if a.kind == ArtifactKind.SCREENSHOT and a.run_step_id in step_ids
        ]
        # 渲染器只画第一张证据图，因此在第一张
        # 真正能读到的图处停止——避免把所有截图都 base64 进内存
        # （在 npx 笔记本目标上很重要）。
        for a in artifacts:
            raw = await file_storage.read_bytes(a.url)
            if raw is None:
                continue
            b64 = base64.b64encode(raw).decode("ascii")
            return run_steps, [f"data:{a.mime_type};base64,{b64}"]
        return run_steps, []
