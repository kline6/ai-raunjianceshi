"""M5-1 时间旅行回放状态增量测试用例。

分为两层：对 :func:`compute_state_delta` 的纯单元测试（不使用数据库）以及一个端点测试，该测试会初始化一个带有两个步骤的运行，每个步骤携带 ``state_snapshot``，并断言第二个步骤的状态增量反映了添加、移除或更改的键。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_api.services.replay_service import compute_state_delta
from divine_db.models.case import TestCase
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run, RunStep
from divine_shared.domain.enums import CaseSource, RunTrigger, StepOutcome

if TYPE_CHECKING:
    from api_harness import ApiDb


def test_compute_state_delta_added_removed_changed() -> None:
    prev = {"url": "/a", "count": 1, "gone": True}
    cur = {"url": "/b", "count": 1, "added": "x"}
    delta = compute_state_delta(prev, cur)
    ops = {(c.path, c.op) for c in delta}
    assert ("url", "changed") in ops
    assert ("gone", "removed") in ops
    assert ("added", "added") in ops
    # 第一个步骤没有先前状态 → 快照键作为添加出现。
    assert all(c.path != "count" for c in delta)


def test_compute_state_delta_first_step_empty() -> None:
    delta = compute_state_delta(None, {"x": 1})
    assert len(delta) == 1
    assert delta[0].op == "added"
    assert delta[0].path == "x"


def test_compute_state_delta_nested_paths() -> None:
    delta = compute_state_delta({"a": {"b": 1}}, {"a": {"b": 2}})
    assert len(delta) == 1
    assert delta[0].path == "a.b"
    assert delta[0].op == "changed"


@pytest.mark.asyncio
async def test_replay_endpoint_returns_per_step_delta(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="replay@example.com")
    ws = await api_db.member_workspace(user, slug="replay-ws")
    proj = Project(workspace_id=ws.id, slug="replay-p", name="P")
    await api_db.add_all([proj])
    suite = Suite(project_id=proj.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(suite_id=suite.id, public_id="TC-REPLAY", name="c", source=CaseSource.MANUAL)
    await api_db.add_all([case])
    run = Run(
        public_id="RUN-REPLAY",
        project_id=proj.id,
        name="r",
        trigger=RunTrigger.MANUAL,
    )
    await api_db.add_all([run])
    await api_db.add_all(
        [
            RunStep(
                run_id=run.id,
                case_id=case.id,
                step_order=0,
                outcome=StepOutcome.PASS,
                state_snapshot={"url": "/login", "loggedIn": False},
            ),
            RunStep(
                run_id=run.id,
                case_id=case.id,
                step_order=1,
                outcome=StepOutcome.PASS,
                state_snapshot={"url": "/dashboard", "loggedIn": True},
            ),
        ]
    )

    async with api_db.client(user) as c:
        body = (
            await c.get(
                f"/api/v1/runs/{run.id}/replay",
                headers={"X-Workspace-Id": ws.id},
            )
        ).json()

    steps = body["steps"]
    assert len(steps) == 2
    # 第一个步骤没有前置状态 → 截图键作为新增项出现。
    assert {ch["op"] for ch in steps[0]["delta"]} == {"added"}
    # 第二步：url 和 loggedIn 改变，其他不变。
    second = {ch["path"]: ch["op"] for ch in steps[1]["delta"]}
    assert second == {"url": "changed", "loggedIn": "changed"}
