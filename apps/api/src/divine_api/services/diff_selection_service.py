"""差异选择服务——编排「解析 → LLM 选择 → 全测试集回退」。

职责：
  1. 接受原始统一差异文本与测试集 id。
  2. 调用 :func:`~divine_agent.generators.diff_selector.parse_diff`（总是调用——
     纯 Python）。
  3. 载入该测试集的 :class:`~divine_db.models.case.TestCase` 行，并
     投影为 :class:`~divine_agent.generators.diff_selector.CaseSummary`
     对象。
  4. 若存在已校验的活跃 :class:`~divine_db.models.llm_config.LLMConfig`，
     调用
     :func:`~divine_agent.generators.diff_selector.select_relevant_cases` 取得
     LLM 缩减后的集合。
  5. 否则返回该测试集中的*全部*用例，
     使 CI 始终有安全的回退。

本服务从不持久化状态——每次差异选择都是临时的。不写审计
日志，因为没有资源被变更。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from divine_agent.generators.diff_selector import (
    CaseSummary,
    DiffSelectionResult,
    parse_diff,
    select_relevant_cases,
)
from divine_db.repositories.llm_configs import LLMConfigRepo
from divine_db.repositories.test_cases import TestCaseRepo

from divine_api.services.llm_credentials import provider_for_config

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

# 接受的最大统一差异大小（字节 / 字符）。在
# 路由层已检查；此处重复作为纵深防御。
MAX_DIFF_CHARS: int = 50_000


class SuiteNotFoundError(Exception):
    """``suite_id`` 在数据库中不存在（未返回任何用例）。"""

    def __init__(self, suite_id: str) -> None:
        super().__init__(f"suite {suite_id} not found")
        self.suite_id = suite_id


class DiffTooLargeError(ValueError):
    """``diff_text`` 超过 :data:`MAX_DIFF_CHARS`。"""

    def __init__(self, length: int) -> None:
        super().__init__(f"diff_text length {length} exceeds {MAX_DIFF_CHARS}")
        self.length = length


class DiffSelectionService:
    """基于差异进行测试选择的无状态编排器。每个请求一个实例。"""

    def __init__(self, db_session: AsyncSession) -> None:
        self._session = db_session

    async def select(
        self,
        *,
        suite_id: str,
        diff_text: str,
        workspace_id: str,
    ) -> DiffSelectionResult:
        """使用 ``diff_text`` 为 ``suite_id`` 执行差异选择。

                抛出：
                    DiffTooLargeError：``diff_text`` 超过 :data:`MAX_DIFF_CHARS`。
                    SuiteNotFoundError：``suite_id`` 下找不到任何未删除用例。
        """
        if len(diff_text) > MAX_DIFF_CHARS:
            raise DiffTooLargeError(len(diff_text))

        # 1. 解析差异（总是执行）。
        changed_files = parse_diff(diff_text)

        # 2. 载入该测试集中所有未删除用例（其步骤预加载）。
        case_rows = await TestCaseRepo(self._session).list_with_steps_by_suite(suite_id)
        if not case_rows:
            raise SuiteNotFoundError(suite_id)
        all_case_ids = [row.id for row in case_rows]

        # 3. 构建 CaseSummary 投影。
        summaries: list[CaseSummary] = []
        for row in case_rows:
            actions = " ".join(step.action for step in sorted(row.steps, key=lambda s: s.order))
            summaries.append(
                CaseSummary(
                    id=row.id,
                    public_id=row.public_id,
                    name=row.name,
                    step_summary=actions[:200],
                )
            )

        # 4. 仅在工作区 LLM 的连接测试成功之后才使用它。
        active_config = await LLMConfigRepo(self._session).get_active(workspace_id)
        llm_capable = active_config is not None and active_config.last_validated_at is not None

        if not llm_capable:
            return DiffSelectionResult(
                selected_case_ids=all_case_ids,
                rationale="No validated workspace LLM — returning full suite.",
                all_case_ids=all_case_ids,
                selection_mode="fallback_full",
            )

        # 此处 active_config 保证非 None（只有 active_config 不为 None
        # 时 llm_capable 才为 True）。为 mypy 严格模式显式收窄。
        assert active_config is not None
        provider = await provider_for_config(self._session, active_config)

        # 5. LLM 选择。
        return await select_relevant_cases(
            changed_files,
            summaries,
            provider,
            model=active_config.model,
        )
