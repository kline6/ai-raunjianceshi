"""``GET /api/v1/runs/:id/logs`` 分页的测试（M1c 任务 17）。

填充 500 行数据，每行的 ``seq`` 递增，然后遍历这些页面：200 → 200 → 100。
第三页返回的项目少于 ``limit`` 项，因此 ``hasMore`` 为 false。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_db.models.project import Project
from divine_db.models.run import Run
from divine_db.models.run_step_log import RunStepLog
from divine_shared.domain.enums import RunTrigger

if TYPE_CHECKING:
    from api_harness import ApiDb


@pytest.mark.asyncio
async def test_logs_paginate_500(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="run-logs-page@example.com")
    ws = await api_db.member_workspace(user, slug="run-logs-page-ws")
    proj = Project(workspace_id=ws.id, slug="run-logs-page-p", name="P")
    await api_db.add_all([proj])
    run = Run(
        public_id="RUN-LOGS-500",
        project_id=proj.id,
        name="r",
        trigger=RunTrigger.MANUAL,
    )
    await api_db.add_all([run])

    # 批量种植 500 行，序列号为 1..500。分批处理，每次 100，以便在 CI 运行缓慢时，测试容器 Postgres 回程保持快速。
    # 合理性：页面按顺序覆盖序列号 1..500，没有空缺或重叠。
    for start in range(1, 501, 100):
        await api_db.add_all(
            [
                RunStepLog(run_id=run.id, seq=s, level="info", message=f"m{s}")
                for s in range(start, start + 100)
            ]
        )

    async with api_db.client(user) as c:
        page1 = (
            await c.get(
                f"/api/v1/runs/{run.id}/logs?cursor=0&limit=200",
                headers={"X-Workspace-Id": ws.id},
            )
        ).json()
        page2 = (
            await c.get(
                f"/api/v1/runs/{run.id}/logs?cursor={page1['nextCursor']}&limit=200",
                headers={"X-Workspace-Id": ws.id},
            )
        ).json()
        page3 = (
            await c.get(
                f"/api/v1/runs/{run.id}/logs?cursor={page2['nextCursor']}&limit=200",
                headers={"X-Workspace-Id": ws.id},
            )
        ).json()

    assert len(page1["items"]) == 200
    assert len(page2["items"]) == 200
    assert len(page3["items"]) == 100
    assert page3["hasMore"] is False
    # """针对 ``GET /api/v1/runs/:id/logs`` 的游标分页测试（M1c 任务 17）。 种植 500 行，序列号递增，然后遍历页面：200 → 200 → 100。第三页返回的项目少于 ``limit``，因此 ``hasMore`` 为 false。 """
    seqs = [it["seq"] for it in page1["items"] + page2["items"] + page3["items"]]
    assert seqs == list(range(1, 501))
