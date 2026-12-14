"""M5-3工作区提示-分支覆盖层的测试。

纯：`loader.list_prompts` 列出打包的默认值。端点：管理员创建一个分支，它显示为活动覆盖，解析器返回分支内容（证明覆盖层在文件默认之上），删除它将恢复默认值。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_agent.prompts.loader import list_prompts, read_prompt
from divine_api.services.prompt_resolver import resolve_and_pin, resolve_prompt
from divine_db.models.workspace_capability import WorkspaceCapability
from divine_shared.domain.enums import AutonomyLevel, Role

if TYPE_CHECKING:
    from api_harness import ApiDb


def test_list_prompts_includes_known_defaults() -> None:
    names = list_prompts("v1")
    assert "generate-from-prd" in names
    assert "converse" in names
    assert names == sorted(names)


@pytest.mark.asyncio
async def test_fork_overrides_then_delete_reverts(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="prompt-admin@example.com")
    ws = await api_db.seed_workspace(slug="prompt-ws", name="Prompt WS")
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
    forked = "You are a FORKED prompt for this workspace.\n"

    async with api_db.client(user) as c:
        # 还没有分支 → 列表报告默认未被覆盖。
        before = await c.get("/api/v1/prompts", headers=headers)
        assert before.status_code == 200
        prd_row = next(p for p in before.json()["items"] if p["name"] == "generate-from-prd")
        assert prd_row["hasActiveFork"] is False
        assert prd_row["baseVersion"] == "v2"

        created = await c.post(
            "/api/v1/prompts/generate-from-prd/forks",
            json={"content": forked, "label": "experiment"},
            headers=headers,
        )
        assert created.status_code == 201
        assert created.json()["isActive"] is True
        assert created.json()["forkVersion"] == 1
        assert created.json()["baseVersion"] == "v2"

        after = await c.get("/api/v1/prompts", headers=headers)
        prd_after = next(p for p in after.json()["items"] if p["name"] == "generate-from-prd")
        assert prd_after["hasActiveFork"] is True
        assert prd_after["activeForkVersion"] == 1

    # 解析器返回分支内容（覆盖层在文件默认之上）。
    async with api_db.maker() as session:
        content, source = await resolve_prompt(
            session, workspace_id=ws.id, prompt_name="generate-from-prd"
        )
        assert content == forked
        assert source == "fork:v1"

    async with api_db.client(user) as c:
        detail = await c.get("/api/v1/prompts/generate-from-prd", headers=headers)
        assert detail.json()["baseVersion"] == "v2"
        assert detail.json()["defaultContent"] == read_prompt("generate-from-prd", "v2")
        override_id = detail.json()["forks"][0]["id"]
        deleted = await c.delete(f"/api/v1/prompts/forks/{override_id}", headers=headers)
        assert deleted.status_code == 204

    # 删除后，解析器回退到文件默认。
    async with api_db.maker() as session:
        content, source = await resolve_prompt(
            session, workspace_id=ws.id, prompt_name="generate-from-prd"
        )
        assert content == read_prompt("generate-from-prd", "v2")
        assert source == "file:v2"
        old_text, old = await resolve_and_pin(
            session, workspace_id=ws.id, prompt_name="generate-from-prd", base_version="v1"
        )
        new_text, new = await resolve_and_pin(
            session, workspace_id=ws.id, prompt_name="generate-from-prd"
        )
        assert old_text == read_prompt("generate-from-prd", "v1")
        assert new_text == content
        assert old.version == "v1" and new.version == "v2"
        assert old.id != new.id and old.hash != new.hash


@pytest.mark.asyncio
async def test_fork_forbidden_for_qa(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="prompt-qa@example.com")
    ws = await api_db.member_workspace(user, slug="prompt-qa-ws")  # QA默认

    async with api_db.client(user) as c:
        res = await c.post(
            "/api/v1/prompts/converse/forks",
            json={"content": "x"},
            headers={"X-Workspace-Id": ws.id},
        )

    assert res.status_code == 403
