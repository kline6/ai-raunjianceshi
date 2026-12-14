"""工作区提示词派生（fork）端点（M5-3）。

在基于文件的默认提示词之上叠加的、由数据库支撑的覆盖层。读取
（列出默认项、查看某个提示词及其派生版本）对任何工作区
成员可用；派生变更要求 ADMIN+ 且 LLM 已就绪，因为只有配置了
LLM 时提示词派生才有意义。文件默认值始终
作为兜底，因此 ZERO / 默认路径从不受影响。
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Literal

from divine_agent.prompts.loader import (
    PromptNotFoundError,
    default_prompt_version,
    list_prompts,
    prompt_hash,
    read_prompt,
)
from divine_db.audit import write_audit
from divine_db.repositories.prompt_experiments import PromptExperimentCreate, PromptExperimentRepo
from divine_db.repositories.workspace_prompt_overrides import WorkspacePromptOverrideRepo
from divine_shared.domain.enums import Role
from fastapi import APIRouter, Depends, HTTPException, status

from divine_api.auth.db import get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.deps.tier import require_llm_ready
from divine_api.schemas.prompts import (
    ExperimentOutcomeBody,
    ExperimentVariantStats,
    PromptDefaultPublic,
    PromptDetailPublic,
    PromptExperimentCreateBody,
    PromptExperimentListEnvelope,
    PromptExperimentPublic,
    PromptForkCreate,
    PromptForkPublic,
    PromptListEnvelope,
)

if TYPE_CHECKING:
    from divine_db.models.prompt_experiment import PromptExperiment
    from divine_db.models.workspace_prompt_override import WorkspacePromptOverride
    from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/api/v1", tags=["prompts"])

_FORK_ROLES: set[Role] = {Role.ADMIN, Role.OWNER}


def _as_uuid(user_id: str | None) -> uuid.UUID | None:
    """把字符串形式的 ``ctx.user_id`` 转成 UUID 赋给 ``created_by``（None 安全）。"""
    try:
        return uuid.UUID(user_id) if user_id else None
    except (ValueError, AttributeError):
        return None


def _fork_public(row: WorkspacePromptOverride, *, with_content: bool) -> PromptForkPublic:
    return PromptForkPublic(
        id=row.id,
        prompt_name=row.prompt_name,
        base_version=row.base_version,
        fork_version=row.fork_version,
        label=row.label,
        is_active=row.is_active,
        hash=row.hash,
        content=row.content if with_content else None,
        created_at=row.created_at,
    )


@router.get("/prompts", response_model=PromptListEnvelope)
async def list_default_prompts(
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> PromptListEnvelope:
    """列出每个可覆盖的默认提示词，以及工作区是否派生了它。"""
    active_by_name: dict[str, int] = {}
    for row in await WorkspacePromptOverrideRepo(session).list_for_workspace(ctx.workspace_id):
        if row.is_active:
            active_by_name[row.prompt_name] = row.fork_version
    items = [
        PromptDefaultPublic(
            name=name,
            base_version=default_prompt_version(name),
            has_active_fork=name in active_by_name,
            active_fork_version=active_by_name.get(name),
        )
        for name in list_prompts()
    ]
    return PromptListEnvelope(items=items)


@router.get("/prompts/{prompt_name}", response_model=PromptDetailPublic)
async def get_prompt_detail(
    prompt_name: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> PromptDetailPublic:
    """返回某个提示词的文件默认内容 + 工作区的派生历史。"""
    try:
        base_version = default_prompt_version(prompt_name)
        default_content = read_prompt(prompt_name, base_version)
    except PromptNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="prompt not found"
        ) from exc
    forks = await WorkspacePromptOverrideRepo(session).list_for_workspace(
        ctx.workspace_id, prompt_name=prompt_name
    )
    return PromptDetailPublic(
        name=prompt_name,
        base_version=base_version,
        default_content=default_content,
        forks=[_fork_public(f, with_content=True) for f in forks],
    )


@router.post(
    "/prompts/{prompt_name}/forks",
    response_model=PromptForkPublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(_FORK_ROLES)), Depends(require_llm_ready)],
)
async def create_prompt_fork(
    prompt_name: str,
    body: PromptForkCreate,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> PromptForkPublic:
    """为工作区创建 ``prompt_name`` 的新版本化派生。"""
    # 该提示词必须作为文件默认值存在才可派生。
    base_version = (
        body.base_version
        if "base_version" in body.model_fields_set
        else default_prompt_version(prompt_name)
    )
    try:
        read_prompt(prompt_name, base_version)
    except PromptNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="prompt not found"
        ) from exc
    row = await WorkspacePromptOverrideRepo(session).create_fork(
        workspace_id=ctx.workspace_id,
        prompt_name=prompt_name,
        base_version=base_version,
        content=body.content,
        content_hash=prompt_hash(body.content),
        label=body.label,
        created_by=_as_uuid(ctx.user_id),
        activate=body.activate,
    )
    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="prompt.fork.create",
        resource_type="workspace_prompt_override",
        resource_id=row.id,
        metadata={"prompt_name": prompt_name, "fork_version": row.fork_version},
    )
    await session.commit()
    await session.refresh(row)
    return _fork_public(row, with_content=True)


@router.post(
    "/prompts/forks/{override_id}/activate",
    response_model=PromptForkPublic,
    dependencies=[Depends(require_role(_FORK_ROLES)), Depends(require_llm_ready)],
)
async def activate_prompt_fork(
    override_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> PromptForkPublic:
    """把某个派生设为该提示词的生效覆盖。"""
    row = await WorkspacePromptOverrideRepo(session).activate(ctx.workspace_id, override_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="fork not found")
    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="prompt.fork.activate",
        resource_type="workspace_prompt_override",
        resource_id=row.id,
        metadata={"prompt_name": row.prompt_name, "fork_version": row.fork_version},
    )
    await session.commit()
    await session.refresh(row)
    return _fork_public(row, with_content=True)


@router.delete(
    "/prompts/forks/{override_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_role(_FORK_ROLES)), Depends(require_llm_ready)],
)
async def delete_prompt_fork(
    override_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """删除一个派生。若它原先生效，则把提示词恢复为文件默认值。"""
    repo = WorkspacePromptOverrideRepo(session)
    row = await repo.get_by_id(override_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="fork not found")
    await session.delete(row)
    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="prompt.fork.delete",
        resource_type="workspace_prompt_override",
        resource_id=override_id,
        metadata={"prompt_name": row.prompt_name},
    )
    await session.commit()


# ---------------------------------------------------------------------------
# 提示词 A/B 实验（M5-4）。
# ---------------------------------------------------------------------------


def _conversion(successes: int, impressions: int) -> float:
    return round(100.0 * successes / impressions, 1) if impressions else 0.0


def _experiment_public(exp: PromptExperiment) -> PromptExperimentPublic:
    a = ExperimentVariantStats(
        variant="A",
        override_id=exp.variant_a_override_id,
        impressions=exp.a_impressions,
        successes=exp.a_successes,
        conversion_pct=_conversion(exp.a_successes, exp.a_impressions),
    )
    b = ExperimentVariantStats(
        variant="B",
        override_id=exp.variant_b_override_id,
        impressions=exp.b_impressions,
        successes=exp.b_successes,
        conversion_pct=_conversion(exp.b_successes, exp.b_impressions),
    )
    # 只有当两个变体都有数据后，才按转化率宣布胜出者。
    winner: str | None = None
    if a.impressions > 0 and b.impressions > 0 and a.conversion_pct != b.conversion_pct:
        winner = "A" if a.conversion_pct > b.conversion_pct else "B"
    return PromptExperimentPublic(
        id=exp.id,
        prompt_name=exp.prompt_name,
        status=exp.status,
        split_pct=exp.split_pct,
        variant_a=a,
        variant_b=b,
        winner=winner,
        created_at=exp.created_at,
    )


@router.get("/prompt-experiments", response_model=PromptExperimentListEnvelope)
async def list_prompt_experiments(
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> PromptExperimentListEnvelope:
    """列出工作区的提示词 A/B 实验及其实时统计。"""
    rows = await PromptExperimentRepo(session).list_for_workspace(ctx.workspace_id)
    return PromptExperimentListEnvelope(items=[_experiment_public(r) for r in rows])


@router.post(
    "/prompt-experiments",
    response_model=PromptExperimentPublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(_FORK_ROLES)), Depends(require_llm_ready)],
)
async def create_prompt_experiment(
    body: PromptExperimentCreateBody,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> PromptExperimentPublic:
    """在 ``prompt_name`` 的两个变体之间启动 A/B 测试。

    变体覆盖 id 为 ``null`` 表示文件默认值。该提示词必须
    作为文件默认值存在；引用的派生必须属于本工作区。
    """
    try:
        read_prompt(body.prompt_name, default_prompt_version(body.prompt_name))
    except PromptNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="prompt not found"
        ) from exc
    fork_repo = WorkspacePromptOverrideRepo(session)
    for override_id in (body.variant_a_override_id, body.variant_b_override_id):
        if override_id is None:
            continue
        fork = await fork_repo.get_by_id(override_id)
        if fork is None or fork.workspace_id != ctx.workspace_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="variant fork not found"
            )
    repo = PromptExperimentRepo(session)
    row = await repo.create(
        PromptExperimentCreate(
            workspace_id=ctx.workspace_id,
            prompt_name=body.prompt_name,
            variant_a_override_id=body.variant_a_override_id,
            variant_b_override_id=body.variant_b_override_id,
            split_pct=body.split_pct,
            created_by=_as_uuid(ctx.user_id),
        )
    )
    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="prompt.experiment.create",
        resource_type="prompt_experiment",
        resource_id=row.id,
        metadata={"prompt_name": body.prompt_name, "split_pct": body.split_pct},
    )
    await session.commit()
    await session.refresh(row)
    return _experiment_public(row)


@router.post(
    "/prompt-experiments/{experiment_id}/stop",
    response_model=PromptExperimentPublic,
    dependencies=[Depends(require_role(_FORK_ROLES)), Depends(require_llm_ready)],
)
async def stop_prompt_experiment(
    experiment_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> PromptExperimentPublic:
    """停止一个实验（后续解析回落到派生 / 默认值）。"""
    row = await PromptExperimentRepo(session).stop(ctx.workspace_id, experiment_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="experiment not found")
    await session.commit()
    await session.refresh(row)
    return _experiment_public(row)


@router.post(
    "/prompt-experiments/{experiment_id}/outcome",
    response_model=PromptExperimentPublic,
)
async def record_experiment_outcome(
    experiment_id: str,
    body: ExperimentOutcomeBody,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> PromptExperimentPublic:
    """为某个变体记录一次成功/失败结果（任何工作区成员均可）。"""
    repo = PromptExperimentRepo(session)
    exp = await repo.get_by_id(experiment_id)
    if exp is None or exp.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="experiment not found")
    variant: Literal["A", "B"] = "A" if body.variant == "A" else "B"
    row = await repo.record_outcome(experiment_id, variant, success=body.success)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="experiment not found")
    await session.commit()
    await session.refresh(row)
    return _experiment_public(row)
