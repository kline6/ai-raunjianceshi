"""``GET /api/v1/runs/summary`` 的测试用例 (CRITICAL C4)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_db.models.project import Project
from divine_db.models.run import Run
from divine_shared.domain.enums import RunStatus, RunTrigger

if TYPE_CHECKING:
    from api_harness import ApiDb


def _run(project_id: str, public_id: str, **kw: object) -> Run:
    return Run(
        public_id=public_id,
        project_id=project_id,
        name="run",
        trigger=RunTrigger.MANUAL,
        **kw,
    )


@pytest.mark.asyncio
async def test_runs_summary_counts_by_status(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="run-sum-status@example.com")
    ws = await api_db.member_workspace(user, slug="run-sum-status-ws")
    proj = Project(workspace_id=ws.id, slug="run-sum-p", name="P")
    await api_db.add_all([proj])
    await api_db.add_all(
        [
            _run(proj.id, "RUN-SS1", status=RunStatus.PASS, duration_ms=1000),
            _run(proj.id, "RUN-SS2", status=RunStatus.PASS, duration_ms=2000),
            _run(proj.id, "RUN-SS3", status=RunStatus.FAIL, duration_ms=3000),
            _run(proj.id, "RUN-SS4", status=RunStatus.ERROR, duration_ms=4000),
            _run(proj.id, "RUN-SS5", status=RunStatus.RUNNING),
            _run(proj.id, "RUN-SS6", status=RunStatus.QUEUED),
            _run(proj.id, "RUN-SS7", status=RunStatus.QUEUED),
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/runs/summary", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    body = resp.json()
    assert body["active"] == 1
    assert body["passed"] == 2
    assert body["failed"] == 2  # 失败 + 错误
    assert body["queued"] == 2
    # 四次非空持续时间的平均值 = (1000+2000+3000+4000)/4
    assert body["avgDurationMs"] == 2500
    # 今天统计每次插入的运行（时钟冻结会更干净，但测试容器支持的运行创建时间是服务器 NOW()，所以今天 >= 7）。
    # """针对 ``GET /api/v1/runs/summary`` 的测试（关键问题 C4）。 """
    assert body["today"] >= 7


@pytest.mark.asyncio
async def test_runs_summary_workspace_isolated(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="run-sum-iso@example.com")
    ws = await api_db.member_workspace(user, slug="run-sum-iso-ws")
    other = await api_db.seed_workspace(slug="run-sum-iso-other", name="Other")
    mine = Project(workspace_id=ws.id, slug="mine", name="Mine")
    theirs = Project(workspace_id=other.id, slug="theirs", name="Theirs")
    await api_db.add_all([mine, theirs])
    await api_db.add_all(
        [
            _run(mine.id, "RUN-MINE", status=RunStatus.PASS),
            _run(theirs.id, "RUN-THEIRS-A", status=RunStatus.PASS),
            _run(theirs.id, "RUN-THEIRS-B", status=RunStatus.FAIL),
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/runs/summary", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    body = resp.json()
    assert body["passed"] == 1
    assert body["failed"] == 0
