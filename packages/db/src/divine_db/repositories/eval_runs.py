"""EvalRun 仓储（M5-2）。

支撑分数回归看板：:meth:`list_by_workspace` 返回某工作区的 eval 执行
（最新在前，可选过滤到单个套件），于是 UI 能画出通过率随时间
的变化并发现相邻执行之间的回归。

"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import select
from divine_db.models.eval_run import EvalRun
from divine_db.repositories.base import AsyncRepository

if TYPE_CHECKING:
    from collections.abc import Sequence


class EvalRunCreate(BaseModel):
    workspace_id: str
    eval_suite_name: str
    fixtures_count: int
    passed: int
    failed: int
    model_id: str
    prompt_version_id: str | None = None
    results_json: dict[str, object]


class EvalRunUpdate(BaseModel):
    """eval 执行是不可变快照 —— 没有可更新的字段。"""


class EvalRunRepo(AsyncRepository[EvalRun, EvalRunCreate, EvalRunUpdate]):
    model = EvalRun

    async def list_by_workspace(
        self,
        workspace_id: str,
        *,
        suite_name: str | None = None,
        limit: int = 50,
    ) -> Sequence[EvalRun]:
        """返回某工作区的 eval 执行，最新在前，可选单个套件。

        供回归图的有界读取（``limit`` ≤ 100）—— 无游标。

        """
        stmt = select(EvalRun).where(EvalRun.workspace_id == workspace_id)
        if suite_name is not None:
            stmt = stmt.where(EvalRun.eval_suite_name == suite_name)
        stmt = stmt.order_by(EvalRun.run_at.desc(), EvalRun.id.desc()).limit(limit)
        return (await self.session.scalars(stmt)).all()
