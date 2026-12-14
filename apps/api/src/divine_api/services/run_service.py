"""RunService + RunArtifactSignedUrlService——经「项目 -> 工作区」限定作用域。

``RunArtifactSignedUrlService`` 为产物对象生成预签名下载 URL。
MinIO/S3 预签名被藏在 ``_presign``（一个普通可调用对象）后面，
使测试可以 monkeypatch 它而无需 aioboto3 依赖；M3 会用真实的
``aioboto3`` ``generate_presigned_url`` 调用替换该桩。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import write_audit
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Suite
from divine_db.models.run import Run as RunRow
from divine_db.models.run import RunStep
from divine_db.public_id import set_workspace_id
from divine_db.repositories.mcp_providers import McpProviderRepo
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.runs import RunRepo
from divine_db.repositories.suites import SuiteRepo
from divine_shared.domain.enums import RunStatus, RunTrigger, StepOutcome
from divine_shared.schemas.responses import ArtifactOut, RunOut, SignedUrlOut

from divine_api.deps.scope import TenantContext
from divine_api.deps.tier import ensure_llm_ready
from divine_api.services.project_scope import project_belongs_to_workspace
from divine_api.services.test_case_validator import BUNDLED_MCP_PROVIDERS

# ``create_run`` 始终接受的随包 MCP 服务商名，即使
# 工作区没有在 ``mcp_providers`` 中注册它们。放在此处（而不是
# 从 divine_mcp 导入）使 API 服务不会把仅执行器使用的
# MCP 包拉进自己的 import 图。
# 唯一事实来源——见 ``BUNDLED_MCP_PROVIDERS`` 上的说明。
_BUNDLED_MCP_PROVIDERS = BUNDLED_MCP_PROVIDERS

# 预签名 URL 的默认有效期（秒）。
DEFAULT_SIGNED_URL_TTL = 900


class RunService:
    def __init__(self, ctx: TenantContext, repo: RunRepo, project_repo: ProjectRepo) -> None:
        self._ctx, self._repo = ctx, repo
        self._project_repo, self._session = project_repo, repo.session

    async def _project_in_scope(self, project_id: str) -> bool:
        project = await self._project_repo.get_by_id(project_id)
        return project is not None and project.workspace_id == self._ctx.workspace_id

    async def list(
        self,
        project_id: str,
        *,
        status: RunStatus | None = None,
        branch: str | None = None,
        env: str | None = None,
        limit: int = 20,
    ) -> list[RunOut] | None:
        if not await self._project_in_scope(project_id):
            return None
        rows, _ = await self._repo.list_by_project(
            project_id, status=status, branch=branch, env=env, limit=limit
        )
        return [RunOut.model_validate(r) for r in rows]

    async def get_by_id(self, run_id: str) -> RunOut | None:
        pair = await self._repo.get_with_summary(run_id)
        if pair is None:
            return None
        run, summary = pair
        if not await self._project_in_scope(run.project_id):
            return None
        # RunOut 消费 summary dataclass 中重新计算的计数，
        # 而不是（现在不再触碰的）ORM 反规范化列，使在途执行
        # 仍能反映实时步骤结果。
        return RunOut.model_validate(run).model_copy(
            update={
                "total_steps": summary.total_steps,
                "passed_steps": summary.passed_steps,
                "failed_steps": summary.failed_steps,
            },
        )

    # -- M1c Task 15 变更 ----------------------------------------------------

    async def get(self, run_id: str) -> RunRow | None:
        """在作用域内时返回原始 :class:`Run` 行，否则 ``None``。

                供取消 / 重跑端点使用，它们要读元数据 blob
                （``arq_job_id``）——``RunOut`` 投影会丢掉这些列。
        """
        run = await self._repo.get_by_id(run_id)
        if run is None or not await self._project_in_scope(run.project_id):
            return None
        return run

    async def update_status(
        self,
        run_id: str,
        status: RunStatus,
        *,
        started_at: datetime | None = None,
        completed_at: datetime | None = None,
        duration_ms: int | None = None,
    ) -> RunRow | None:
        """保留作用域安全的 :meth:`RunRepo.update_status` 薄直通。"""
        run = await self._repo.get_by_id(run_id)
        if run is None or not await self._project_in_scope(run.project_id):
            return None
        return await self._repo.update_status(
            run_id,
            status,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
        )

    async def create_run(
        self,
        *,
        project_id: str,
        name: str,
        selection: Sequence[dict[str, object]],
        branch: str | None,
        commit_sha: str | None,
        env: str,
        trigger: RunTrigger,
        user_id: str | None,
        mcp_routing_override: dict[str, str] | None,
        triggered_by: str | None = None,
        playwright_config: dict[str, Any] | None = None,
    ) -> RunRow:
        """校验、插入一行 ``runs``，并追加审计日志。

                按顺序校验：

                1. 项目必须存在**且**属于本请求的工作区（跨工作区
                   项目 id 抛 ``ValueError("project not found")``，路由
                   映射为 400——这是有意的：跨工作区创建
                   必须看起来与「不存在」完全一致，以避免枚举
                   预言机）。
                2. ``selection`` 非空。
                3. 每个 ``case_id`` 都解析到一个测试集活在
                   ``project_id`` 下的 TestCase。
                4. 每个步骤的 ``mcp_provider`` 要么是随包内置项，要么是
                   工作区注册的 ``mcp_providers`` 行。
                成功时：插入一行状态为 ``QUEUED`` 的 :class:`Run`，其
                JSON 元数据 blob 携带选择 +
                路由覆盖（供编排器之后重建）；随后
                追加一行 ``run.create`` 审计。会话**不**在此提交
                ——路由在附加 ARQ 作业 id 后提交，使执行
                行 + 作业 id 原子落地。

                设置了 ``triggered_by`` 时覆盖按行的 ``triggered_by`` 字符串
                （如 webhook 接收方传 ``"webhook:gitlab"``）；否则使用
                UUID ``user_id`` 值。``user_id`` 可为 ``None``（无归属的
                webhook 驱动执行）——此时审计行的 ``user_id`` 省略
                （审计表允许 NULL user_id，与后台作业语义一致）。
        """
        project = await self._project_repo.get_by_id(project_id)
        if project is None or project.workspace_id != self._ctx.workspace_id:
            raise ValueError("project not found")
        if not selection:
            raise ValueError("selection cannot be empty")

        registered = {
            p.name
            for p in await McpProviderRepo(self._session).list_by_workspace(project.workspace_id)
        }
        registered |= set(_BUNDLED_MCP_PROVIDERS)

        case_ids: list[str] = []
        for item in selection:
            case_id_raw = item.get("case_id")
            if not isinstance(case_id_raw, str):
                raise ValueError("selection item missing caseId")
            case_ids.append(case_id_raw)

        case_rows = await self._session.execute(
            select(TestCase.id, Suite.project_id)
            .join(Suite, Suite.id == TestCase.suite_id)
            .where(TestCase.id.in_(case_ids))
        )
        case_projects: dict[str, str] = {
            case_id: row_project_id for case_id, row_project_id in case_rows
        }
        for case_id in case_ids:
            if case_projects.get(case_id) != project_id:
                raise ValueError(f"case {case_id} not in project")

        step_rows = await self._session.execute(
            select(TestStep.id, TestStep.mcp_provider)
            .where(TestStep.case_id.in_(case_ids))
            .order_by(TestStep.case_id, TestStep.order)
        )
        for step_id, provider_name in step_rows:
            if provider_name and provider_name not in registered:
                raise ValueError(f"step {step_id} references unregistered MCP {provider_name}")

        # 创建执行时快照计划用例，使历史执行不可变
        tc_info_rows = (
            await self._session.execute(
                select(
                    TestCase.id,
                    TestCase.public_id,
                    TestCase.title,
                    func.count(TestStep.id),
                )
                .outerjoin(TestStep, TestStep.case_id == TestCase.id)
                .where(TestCase.id.in_(case_ids))
                .group_by(TestCase.id, TestCase.public_id, TestCase.title)
            )
        ).all()
        tc_info_map = {row[0]: (row[1], row[2], int(row[3] or 0)) for row in tc_info_rows}
        planned_cases_snapshot: list[dict[str, Any]] = []
        for item in selection:
            cid = item.get("case_id")
            if isinstance(cid, str) and cid in tc_info_map:
                pid, title, count = tc_info_map[cid]
                sel_steps = item.get("selected_step_ids")
                total_s = len(sel_steps) if isinstance(sel_steps, list) else count
                planned_cases_snapshot.append(
                    {
                        "case_id": cid,
                        "case_public_id": pid,
                        "case_title": title,
                        "total_steps": total_s,
                    }
                )

        # ``metadata_json`` 载荷是 JSON 可序列化的：每个选择 dict
        # 都来自上游 Pydantic ``model_dump``，路由覆盖是
        # ``dict[str, str] | None``。按 ``dict[str, Any]`` 定型，使
        # JSONB 列能容忍混合形状，而我们无需为临时
        # 元数据发明一个类型别名。
        metadata: dict[str, Any] = {
            "selection": selection,
            "planned_cases": planned_cases_snapshot,
            "mcp_routing_override": mcp_routing_override,
            **({"playwright_config": playwright_config} if playwright_config is not None else {}),
        }
        await ensure_llm_ready(self._session, self._ctx.workspace_id)
        run = RunRow(
            project_id=project_id,
            name=name,
            branch=branch,
            commit_sha=commit_sha,
            env=env,
            trigger=trigger,
            triggered_by=triggered_by if triggered_by is not None else user_id,
            status=RunStatus.QUEUED,
            metadata_json=metadata,
        )
        # ``before_insert`` 监听器在看到下面的瞬时
        # workspace-id 属性后填充 ``public_id``——见 divine_db.public_id。
        set_workspace_id(run, project.workspace_id)
        self._session.add(run)
        await self._session.flush()

        await write_audit(
            self._session,
            workspace_id=project.workspace_id,
            user_id=user_id,
            action="run.create",
            resource_type="run",
            resource_id=run.id,
            metadata={"trigger": trigger.value, "selection_size": len(selection)},
        )
        return run

    async def create_run_for_suite(
        self,
        *,
        suite_id: str,
        name: str | None,
        branch: str | None,
        commit_sha: str | None,
        env: str,
        trigger: RunTrigger,
        user_id: str | None,
        mcp_routing_override: dict[str, str] | None,
        playwright_config: dict[str, Any] | None = None,
    ) -> RunRow:
        """把一个测试集内所有活跃用例作为**一个**整体执行跑（QA 测试集执行入口）。

                在作用域内解析该测试集，按测试集顺序从其活跃用例推导
                选择（``SuiteRepo.active_case_ids_in_order``），再委托
                给 :meth:`create_run`，使所有既有校验（MCP 服务商检查、
                LLM 就绪门禁与审计）原样适用。``name`` 默认取测试集
                名。测试集缺失/跨工作区时抛 ``ValueError("suite not found")``，
                空测试集抛 ``ValueError("suite has no active cases")``——
                路由把两者映射为 400/404。
        """
        suite_repo = SuiteRepo(self._session)
        suite = await suite_repo.get_active_by_id(suite_id)
        if suite is None or not await self._project_in_scope(suite.project_id):
            raise ValueError("suite not found")
        case_ids = await suite_repo.active_case_ids_in_order(suite_id)
        if not case_ids:
            raise ValueError("suite has no active cases")
        selection: list[dict[str, object]] = [{"case_id": cid} for cid in case_ids]
        run = await self.create_run(
            project_id=suite.project_id,
            name=name or suite.name,
            selection=selection,
            branch=branch,
            commit_sha=commit_sha,
            env=env,
            trigger=trigger,
            user_id=user_id,
            mcp_routing_override=mcp_routing_override,
            playwright_config=playwright_config,
        )

        run.metadata_json = {**(run.metadata_json or {}), "suite_id": suite_id}
        return run

    async def attach_arq_job_id(self, run_id: str, job_id: str) -> None:
        """把 ARQ 作业 id 打到 ``runs.metadata.arq_job_id`` 上。

                由路由在 ``enqueue_job`` 之后立即调用，使之后的取消
                能伸手进 ARQ 中止正在运行的作业。就地更新该 JSONB 列
                ——SQLAlchemy 会话会在下次 flush 时拾取变更。
        """
        run = await self._repo.get_by_id(run_id)
        if run is None:
            return
        existing = dict(run.metadata_json) if run.metadata_json else {}
        existing["arq_job_id"] = job_id
        run.metadata_json = existing
        await self._session.flush()

    async def clone_for_rerun(
        self,
        src: RunRow,
        *,
        user_id: str,
        failed_only: bool = False,
        case_ids: Sequence[str] | None = None,
        playwright_config: dict[str, Any] | None = None,
    ) -> RunRow:
        """插入一行全新的 QUEUED 执行，克隆 ``src`` 的选择。

                提供 ``case_ids`` 时，新执行只跑这些指定
                用例（按顺序）。``failed_only`` 为 True 时，过滤为在 ``src``
                中步骤结果为 FAIL 或 ERROR 的用例。``selected_step_ids`` 被
                重置为 ``None``，使在测试用例编辑器中做过的任何编辑全新生效。
                克隆之前会检查工作区 LLM 就绪状态。
        """
        project = await self._project_repo.get_by_id(src.project_id)
        if project is None or project.workspace_id != self._ctx.workspace_id:
            raise ValueError("project not found")
        src_metadata: dict[str, Any] = dict(src.metadata_json) if src.metadata_json else {}
        src_metadata.pop("arq_job_id", None)
        original_selection: list[dict[str, Any]] = (
            [dict(item) for item in src_metadata.get("selection", []) if isinstance(item, dict)]
            if isinstance(src_metadata.get("selection"), list)
            else []
        )

        target_case_ids, rerun_mode = await _resolve_rerun_targets(
            self._session,
            src,
            failed_only=failed_only,
            case_ids=case_ids,
            original_selection=original_selection,
        )
        new_selection, run_name = await _build_rerun_selection_and_name(
            self._session, src, target_case_ids, original_selection
        )
        rerun_planned_snapshot = await _build_planned_snapshot(self._session, new_selection)

        effective_pw_config = (
            playwright_config
            if playwright_config is not None
            else src_metadata.get("playwright_config")
        )

        metadata: dict[str, Any] = {
            **({"suite_id": src_metadata["suite_id"]}
               if not failed_only and not case_ids and "suite_id" in src_metadata else {}),
            "selection": new_selection,
            "planned_cases": rerun_planned_snapshot,
            "mcp_routing_override": src_metadata.get("mcp_routing_override"),
            "rerun_of": src.id,
            "rerun_mode": rerun_mode,
            **(
                {"playwright_config": effective_pw_config}
                if effective_pw_config is not None
                else {}
            ),
        }

        await ensure_llm_ready(self._session, self._ctx.workspace_id)
        run = RunRow(
            project_id=src.project_id,
            name=run_name,
            branch=src.branch,
            commit_sha=src.commit_sha,
            env=src.env,
            trigger=RunTrigger.MANUAL,
            triggered_by=user_id,
            status=RunStatus.QUEUED,
            metadata_json=metadata,
        )
        set_workspace_id(run, project.workspace_id)
        self._session.add(run)
        await self._session.flush()

        await write_audit(
            self._session,
            workspace_id=project.workspace_id,
            user_id=user_id,
            action="run.rerun",
            resource_type="run",
            resource_id=run.id,
            metadata={"rerun_of": src.id, "rerun_mode": rerun_mode},
        )
        return run


async def _resolve_rerun_targets(
    session: AsyncSession,
    src: RunRow,
    *,
    failed_only: bool,
    case_ids: Sequence[str] | None,
    original_selection: list[dict[str, Any]],
) -> tuple[list[str] | None, str]:
    if case_ids is not None:
        return [cid for cid in case_ids if isinstance(cid, str)], "selective"
    if not failed_only:
        return None, "full"

    stmt = (
        select(RunStep.case_id)
        .where(
            RunStep.run_id == src.id,
            RunStep.outcome.in_([StepOutcome.FAIL, StepOutcome.ERROR]),
        )
        .distinct()
    )
    failed_set = set((await session.scalars(stmt)).all())

    if src.status in (RunStatus.INTERRUPTED, RunStatus.CANCELLED):
        executed_stmt = select(RunStep.case_id).where(RunStep.run_id == src.id).distinct()
        executed_set = set((await session.scalars(executed_stmt)).all())
        planned_case_ids = [
            item["case_id"]
            for item in original_selection
            if isinstance(item, dict) and isinstance(item.get("case_id"), str)
        ]
        unexecuted_cases = [cid for cid in planned_case_ids if cid not in executed_set]
        target_case_ids = [
            item["case_id"]
            for item in original_selection
            if isinstance(item, dict)
            and (item.get("case_id") in failed_set or item.get("case_id") in unexecuted_cases)
        ]
        if not target_case_ids:
            target_case_ids = list(failed_set.union(unexecuted_cases))
        if not target_case_ids:
            raise ValueError("No failed or incomplete test cases to re-run.")
        return target_case_ids, "resume"

    if not failed_set:
        raise ValueError("No failed test cases to re-run.")

    if original_selection:
        target_case_ids = [
            item["case_id"]
            for item in original_selection
            if isinstance(item, dict) and item.get("case_id") in failed_set
        ]
    else:
        target_case_ids = list(failed_set)
    return target_case_ids, "failed_only"


async def _build_rerun_selection_and_name(
    session: AsyncSession,
    src: RunRow,
    target_case_ids: list[str] | None,
    original_selection: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    if target_case_ids is None:
        new_selection = [{**item, "selected_step_ids": None} for item in original_selection]
        return new_selection, src.name[:250]

    case_project_stmt = (
        select(TestCase.id, TestCase.deleted_at)
        .join(Suite, Suite.id == TestCase.suite_id)
        .where(
            TestCase.id.in_(target_case_ids),
            Suite.project_id == src.project_id,
        )
    )
    case_rows = (await session.execute(case_project_stmt)).all()
    case_project_map = {row[0]: row[1] for row in case_rows}
    for cid in target_case_ids:
        if cid not in case_project_map:
            raise ValueError(f"case {cid} not in project")

    valid_target_ids = [cid for cid in target_case_ids if case_project_map[cid] is None]
    if not valid_target_ids:
        raise ValueError("No active test cases to re-run (cases may have been deleted).")

    new_selection = [{"case_id": cid, "selected_step_ids": None} for cid in valid_target_ids]
    if len(valid_target_ids) == 1:
        tc = await session.scalar(select(TestCase).where(TestCase.id == valid_target_ids[0]))
        raw_title = (
            (tc.title or tc.name or tc.public_id or "1 selected case")
            if tc is not None
            else "1 selected case"
        )
        clean_title = raw_title.removeprefix("Ad-hoc: ").strip()
        run_name = f"Ad-hoc: {clean_title}"[:250]
    else:
        run_name = f"Ad-hoc: {len(valid_target_ids)} selected cases"[:250]
    return new_selection, run_name


async def _build_planned_snapshot(
    session: AsyncSession,
    new_selection: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rerun_case_ids = [
        item["case_id"]
        for item in new_selection
        if isinstance(item, dict) and isinstance(item.get("case_id"), str)
    ]
    rerun_tc_rows = (
        await session.execute(
            select(
                TestCase.id,
                TestCase.public_id,
                TestCase.title,
                func.count(TestStep.id),
            )
            .outerjoin(TestStep, TestStep.case_id == TestCase.id)
            .where(TestCase.id.in_(rerun_case_ids))
            .group_by(TestCase.id, TestCase.public_id, TestCase.title)
        )
    ).all()
    rerun_tc_map = {row[0]: (row[1], row[2], int(row[3] or 0)) for row in rerun_tc_rows}
    rerun_planned_snapshot: list[dict[str, Any]] = []
    for item in new_selection:
        case_id_val = item.get("case_id")
        if isinstance(case_id_val, str) and case_id_val in rerun_tc_map:
            pid, title, count = rerun_tc_map[case_id_val]
            sel_steps = item.get("selected_step_ids")
            total_s = len(sel_steps) if isinstance(sel_steps, list) else count
            rerun_planned_snapshot.append(
                {
                    "case_id": case_id_val,
                    "case_public_id": pid,
                    "case_title": title,
                    "total_steps": total_s,
                }
            )
    return rerun_planned_snapshot


def _presign(object_url: str, *, expires_in: int) -> str:
    """桩预签名器。M3 中会被 aioboto3 的 ``generate_presigned_url`` 替换。

        测试对本模块级函数打猴子补丁。M1a 的桩只追加一段
        查询串，使形状看起来真实。
    """
    return f"{object_url}?X-Amz-Expires={expires_in}&X-Amz-Signature=stub"


class RunArtifactSignedUrlService:
    def __init__(self, ctx: TenantContext, repo: RunRepo, project_repo: ProjectRepo) -> None:
        self._ctx = ctx
        self._repo = repo
        self._project_repo = project_repo

    async def _run_in_scope(self, run_id: str) -> bool:
        run = await self._repo.get_by_id(run_id)
        return run is not None and await project_belongs_to_workspace(
            self._project_repo, run.project_id, self._ctx.workspace_id
        )

    async def list_artifacts(self, run_id: str) -> list[ArtifactOut] | None:
        if not await self._run_in_scope(run_id):
            return None
        rows = await self._repo.get_artifacts(run_id)
        return [ArtifactOut.model_validate(r) for r in rows]

    async def signed_url(
        self, run_id: str, artifact_id: str, *, expires_in: int = DEFAULT_SIGNED_URL_TTL
    ) -> SignedUrlOut | None:
        if not await self._run_in_scope(run_id):
            return None
        artifacts = await self._repo.get_artifacts(run_id)
        artifact = next((a for a in artifacts if a.id == artifact_id), None)
        if artifact is None:
            return None
        url = _presign(artifact.url, expires_in=expires_in)
        return SignedUrlOut(artifact_id=artifact_id, url=url, expires_in=expires_in)
