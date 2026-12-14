"""M5-4提示A/B测试框架的测试。

纯：`choose_variant` 是确定性的且保持比例。端点：管理员启动一个实验（文件默认A vs. 一个分支B）；`resolve_and_pin` 将印象路由到变体并记录它们；结果累积并宣布获胜者。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_api.services.prompt_experiment_service import choose_variant
from divine_api.services.prompt_resolver import resolve_and_pin
from divine_db.models.workspace_capability import WorkspaceCapability
from divine_db.repositories.prompt_experiments import PromptExperimentRepo
from divine_db.repositories.workspace_prompt_overrides import WorkspacePromptOverrideRepo
from divine_shared.domain.enums import AutonomyLevel, Role

if TYPE_CHECKING:
    from api_harness import ApiDb


def test_choose_variant_extremes_and_split() -> None:
    assert choose_variant(0, 0, 0) == "A"
    assert choose_variant(0, 0, 100) == "B"
    # 50/50收敛：从偶数状态开始，下一个印象将去向B。
    assert choose_variant(1, 0, 50) == "B"
    assert choose_variant(1, 1, 50) == "A"


def test_choose_variant_ratio_preserving_over_many() -> None:
    a = b = 0
    for _ in range(100):
        if choose_variant(a, b, 30) == "B":
            b += 1
        else:
            a += 1
    # 约30%的印象去向B（在舍入范围内）。
    assert 28 <= b <= 32


@pytest.mark.asyncio
async def test_experiment_routes_and_picks_winner(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="ab-admin@example.com")
    ws = await api_db.seed_workspace(slug="ab-ws", name="AB WS")
    await api_db.seed_membership(workspace_id=ws.id, user_id=user.id, role=Role.ADMIN)
    await api_db.add_all(
        [
            WorkspaceCapability(
                workspace_id=ws.id,
                autonomy_level=AutonomyLevel.MANUAL,
                features_json={},
            )
        ]
    )
    headers = {"X-Workspace-Id": ws.id}
    forked = "FORKED variant B content\n"

    async with api_db.client(user) as c:
        # B是一个分支；A是文件默认。
        fork = await c.post(
            "/api/v1/prompts/generate-from-prd/forks",
            json={"content": forked, "label": "B", "activate": False},
            headers=headers,
        )
        b_override_id = fork.json()["id"]
        created = await c.post(
            "/api/v1/prompt-experiments",
            json={
                "prompt_name": "generate-from-prd",
                "variant_a_override_id": None,
                "variant_b_override_id": b_override_id,
                "split_pct": 50,
            },
            headers=headers,
        )
        assert created.status_code == 201
        exp_id = created.json()["id"]

    # 驱动少数几种解决方案；印象在两个变体之间分配。
    async with api_db.maker() as session:
        for _ in range(6):
            await resolve_and_pin(session, workspace_id=ws.id, prompt_name="generate-from-prd")
        await session.commit()
        exp = await PromptExperimentRepo(session).get_by_id(exp_id)
        assert exp is not None
        assert exp.a_impressions + exp.b_impressions == 6
        assert exp.a_impressions > 0 and exp.b_impressions > 0

    async with api_db.client(user) as c:
        # 记录B作为更强的变体，然后它获胜。
        await c.post(
            f"/api/v1/prompt-experiments/{exp_id}/outcome",
            json={"variant": "B", "success": True},
            headers=headers,
        )
        listed = await c.get("/api/v1/prompt-experiments", headers=headers)

    row = listed.json()["items"][0]
    assert row["winner"] == "B"

    # 一个也是活动默认覆盖的分支仍然解析为一个变体。
    async with api_db.maker() as session:
        active = await WorkspacePromptOverrideRepo(session).get_active(ws.id, "generate-from-prd")
        # 分支创建时 activate=False，因此没有活动分支——实验驱动它。
        assert active is None
