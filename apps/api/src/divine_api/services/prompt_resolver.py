"""带按工作区覆盖层的提示词解析（M5-3）。

服务层取提示词文本的唯一入口。它会检查该工作区是否有活跃的
:class:`WorkspacePromptOverride`（由数据库支撑的派生）；若没有，
则经 :func:`divine_agent.prompts.loader.read_prompt` 回退到基于文件的默认值。
因此文件默认值始终是安全网——没有派生时
ZERO/默认行为保持不变。

返回 ``(content, source)``，其中 ``source`` 为 ``"fork:v{n}"`` 或
``"file:{version}"``，便于调用方打上可复现性元数据。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from divine_agent.prompts.loader import default_prompt_version, prompt_hash, read_prompt
from divine_db.repositories.prompt_experiments import PromptExperimentRepo
from divine_db.repositories.prompt_versions import PromptVersionRepo
from divine_db.repositories.workspace_prompt_overrides import WorkspacePromptOverrideRepo

from divine_api.services.prompt_experiment_service import choose_variant, variant_override_id

if TYPE_CHECKING:
    from divine_db.models.prompt_version import PromptVersion
    from sqlalchemy.ext.asyncio import AsyncSession


async def resolve_prompt(
    session: AsyncSession,
    *,
    workspace_id: str,
    prompt_name: str,
    base_version: str | None = None,
) -> tuple[str, str]:
    """返回 ``(content, source)``，若存在活跃工作区派生则优先采用。"""
    active = await WorkspacePromptOverrideRepo(session).get_active(workspace_id, prompt_name)
    if active is not None:
        return active.content, f"fork:v{active.fork_version}"
    if base_version is None:
        base_version = default_prompt_version(prompt_name)
    return read_prompt(prompt_name, base_version), f"file:{base_version}"


async def _resolve_with_experiment(
    session: AsyncSession,
    *,
    workspace_id: str,
    prompt_name: str,
    base_version: str,
) -> tuple[str, str] | None:
    """经活跃的 A/B 实验解析内容，并记录一次曝光。

        返回 ``(content, source)``，其中 ``source`` 为 ``ab:{exp_id}:{variant}``，
        若该提示词没有活跃实验则返回 ``None``。所选变体的
        内容是文件默认值（覆盖 id 为 NULL）或派生内容。
    """
    exp = await PromptExperimentRepo(session).get_active(workspace_id, prompt_name)
    if exp is None:
        return None
    variant = choose_variant(exp.a_impressions, exp.b_impressions, exp.split_pct)
    override_id = variant_override_id(exp, variant)
    if override_id is None:
        content = read_prompt(prompt_name, base_version)
    else:
        override = await WorkspacePromptOverrideRepo(session).get_by_id(override_id)
        content = (
            override.content if override is not None else read_prompt(prompt_name, base_version)
        )
    await PromptExperimentRepo(session).record_impression(exp.id, variant)
    return content, f"ab:{exp.id}:{variant}"


async def resolve_and_pin(
    session: AsyncSession,
    *,
    workspace_id: str,
    prompt_name: str,
    base_version: str | None = None,
) -> tuple[str, PromptVersion]:
    """解析生效的提示词，并为可复现把它钉在 ``prompt_versions`` 中。

        优先级：活跃的 A/B 实验（M5-4）优先并记录一次曝光；
        否则活跃派生（M5-3）；否则文件默认值。当结果
        就是纯文件默认值时，版本标签取文件的 ``base_version``（使
        钉住的行正是规范默认值，与 M5-3 之前完全一致）；
        任何覆盖/变体内容都得到内容寻址标签
        （``{base_version}+{hash12}``），使它永不与默认值或其他
        工作区的派生相撞。
    """
    if base_version is None:
        base_version = default_prompt_version(prompt_name)
    experiment = await _resolve_with_experiment(
        session, workspace_id=workspace_id, prompt_name=prompt_name, base_version=base_version
    )
    if experiment is not None:
        content, source = experiment
    else:
        content, source = await resolve_prompt(
            session, workspace_id=workspace_id, prompt_name=prompt_name, base_version=base_version
        )
    content_hash = prompt_hash(content)
    version_label = (
        base_version if source.startswith("file") else f"{base_version}+{content_hash[:12]}"
    )
    row = await PromptVersionRepo(session).ensure(prompt_name, version_label, content, content_hash)
    return content, row
