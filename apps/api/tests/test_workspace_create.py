"""POST /workspaces — 第一个工作区从 UI 启动（狗粮阻塞 #1）。

刚注册或被邀请的用户没有任何工作区（``on_after_register`` 在 M0 中是无效的），因此唯一通过完全使用 web UI 启动空安装的方法是创建工作区端点，使调用者成为拥有者并生成能力行（类似于 ``bootstrap_first_install_superadmin``）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from api_harness import ApiDb


@pytest.mark.asyncio
async def test_create_workspace_makes_caller_owner(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="ws-creator@example.com")

    async with api_db.client(user) as c:
        resp = await c.post("/api/v1/workspaces", json={"name": "My First Workspace"})

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["name"] == "My First Workspace"
    assert body["slug"] == "my-first-workspace"
    ws_id = body["id"]

    # “创建工作区后，创建者必须立即在自己的列表中看到该工作区...”
    async with api_db.client(user) as c:
        listed = await c.get("/api/v1/workspaces")
    assert ws_id in {w["id"] for w in listed.json()}

    # “...作为拥有者成员身份。”
    async with api_db.client(user) as c:
        me = await c.get("/api/v1/auth/me")
    membership = next(m for m in me.json()["memberships"] if m["workspace_id"] == ws_id)
    assert membership["role"] == "OWNER"


@pytest.mark.asyncio
async def test_create_workspace_derives_slug_when_omitted(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="ws-slug@example.com")

    async with api_db.client(user) as c:
        resp = await c.post("/api/v1/workspaces", json={"name": "Acme QA Team!"})

    assert resp.status_code == 201, resp.text
    assert resp.json()["slug"] == "acme-qa-team"


@pytest.mark.asyncio
async def test_create_workspace_duplicate_slug_returns_409(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="ws-dupe@example.com")
    await api_db.seed_workspace(slug="taken-slug", name="Taken")

    async with api_db.client(user) as c:
        resp = await c.post("/api/v1/workspaces", json={"name": "Mine", "slug": "taken-slug"})

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["error"]["code"] == "DUPLICATE_WORKSPACE_SLUG"


@pytest.mark.asyncio
async def test_create_workspace_requires_auth(api_db: ApiDb) -> None:
    async with api_db.client(None) as c:  # “没有 current-user 覆盖 → 真实的 401 路径”
        resp = await c.post("/api/v1/workspaces", json={"name": "Nope"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_create_workspace_seeds_capability(api_db: ApiDb) -> None:
    """工作区启动后加载能力，无需 LLM。"""
    user = await api_db.seed_user(email="ws-cap@example.com")

    async with api_db.client(user) as c:
        resp = await c.post("/api/v1/workspaces", json={"name": "Cap WS"})
        ws_id = resp.json()["id"]
        caps = await c.get("/capabilities", headers={"X-Workspace-Id": ws_id})

    assert caps.status_code == 200, caps.text
    assert "tier" not in caps.json()
    assert caps.json()["llm"]["status"] == "not_configured"
    assert caps.json()["features"]["manual_tcm"] is True
