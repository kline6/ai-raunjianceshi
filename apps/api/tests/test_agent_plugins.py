"""M8 的 /api/v1/agent-plugins CRUD 接口集成测试。

涵盖：
* GET /agent-plugins 列出工作区定义 + 系统插件
* POST /agent-plugins 创建一个定义（201，仅限管理员/所有者）
* GET /agent-plugins/{name} 返回一个定义
* PATCH /agent-plugins/{name} 更新规范
* DELETE /agent-plugins/{name} 软删除（204）
* 观察者角色 → 写操作端点返回 403
* 名称重复 → 409
* 无效 YAML → 400
* 工作区隔离 — 定义在另一个工作区不可见
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import yaml
from divine_db.models.user import User
from divine_db.models.workspace import Workspace
from divine_shared.domain.enums import Role

if TYPE_CHECKING:
    from api_harness import ApiDb

# ---------------------------------------------------------------------------
# 共享的 YAML 固件
# ---------------------------------------------------------------------------

_SPEC_V1 = yaml.safe_dump(
    {
        "name": "test-agent",
        "version": "1.0.0",
        "display_name": "Test Agent",
        "description": "An agent for testing.",
        "system_prompt": "You are a test agent.",
        "tool_whitelist": ["playwright_mcp.navigate"],
    }
)

_SPEC_V2 = yaml.safe_dump(
    {
        "name": "test-agent",
        "version": "2.0.0",
        "display_name": "Test Agent v2",
        "description": "Updated.",
        "system_prompt": "You are an updated test agent.",
        "tool_whitelist": ["playwright_mcp.navigate", "playwright_mcp.screenshot"],
    }
)

_SPEC_OTHER = yaml.safe_dump(
    {
        "name": "other-agent",
        "version": "1.0.0",
        "display_name": "Other Agent",
        "description": "Another agent.",
        "system_prompt": "You are another agent.",
    }
)

_INVALID_YAML = "this: is: not: valid: yaml: {"

_INVALID_SPEC = yaml.safe_dump(
    {
        "name": "Bad Name With Spaces",  # 无效的 slug
        "version": "1.0.0",
        "display_name": "Bad",
        "description": "Bad.",
        "system_prompt": "Bad.",
    }
)


# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------


async def _admin_ws(api_db: ApiDb, slug: str, email: str) -> tuple[User, Workspace]:
    user = await api_db.seed_user(email=email)
    ws = await api_db.seed_workspace(slug=slug, name=slug)
    await api_db.seed_membership(workspace_id=ws.id, user_id=user.id, role=Role.ADMIN)
    return user, ws


async def _viewer_in_ws(api_db: ApiDb, ws_id: str, email: str) -> User:
    user = await api_db.seed_user(email=email)
    await api_db.seed_membership(workspace_id=ws_id, user_id=user.id, role=Role.VIEWER)
    return user


# ---------------------------------------------------------------------------
# GET /agent-plugins
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_agent_plugins_empty(api_db: ApiDb) -> None:
    """空工作区返回空的工作区定义列表。"""
    user, ws = await _admin_ws(api_db, "ap-list-empty", "ap-list-empty@example.com")
    async with api_db.client(user) as c:
        resp = await c.get(
            "/api/v1/agent-plugins",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["workspace_definitions"] == []
    assert isinstance(body["system_plugins"], list)


@pytest.mark.asyncio
async def test_list_agent_plugins_shows_registered(api_db: ApiDb) -> None:
    """POST请求后GET列表返回定义。"""
    user, ws = await _admin_ws(api_db, "ap-list-reg", "ap-list-reg@example.com")
    async with api_db.client(user) as c:
        await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
        resp = await c.get(
            "/api/v1/agent-plugins",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200
    defs = resp.json()["workspace_definitions"]
    assert len(defs) == 1
    assert defs[0]["name"] == "test-agent"
    assert defs[0]["spec_version"] == "1.0.0"


# ---------------------------------------------------------------------------
# POST /agent-plugins
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_post_agent_plugin_creates_201(api_db: ApiDb) -> None:
    """管理员可以创建定义；响应为201且包含正确的字段。"""
    user, ws = await _admin_ws(api_db, "ap-post-ok", "ap-post-ok@example.com")
    async with api_db.client(user) as c:
        resp = await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["name"] == "test-agent"
    assert body["spec_version"] == "1.0.0"
    assert body["is_active"] is True
    assert body["workspace_id"] == ws.id
    assert body["spec"]["name"] == "test-agent"


@pytest.mark.asyncio
async def test_post_agent_plugin_viewer_returns_403(api_db: ApiDb) -> None:
    """观察者角色无法注册定义。"""
    _user, ws = await _admin_ws(api_db, "ap-post-viewer", "ap-post-viewer-admin@example.com")
    viewer = await _viewer_in_ws(api_db, ws.id, "ap-post-viewer@example.com")
    async with api_db.client(viewer) as c:
        resp = await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_post_agent_plugin_duplicate_returns_409(api_db: ApiDb) -> None:
    """注册相同的名称两次 → 409。"""
    user, ws = await _admin_ws(api_db, "ap-post-dup", "ap-post-dup@example.com")
    async with api_db.client(user) as c:
        await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
        resp = await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"]["code"] == "AGENT_DEFINITION_DUPLICATE"


@pytest.mark.asyncio
async def test_post_agent_plugin_invalid_yaml_returns_400(api_db: ApiDb) -> None:
    """无效的YAML → 400。"""
    user, ws = await _admin_ws(api_db, "ap-post-badyaml", "ap-post-badyaml@example.com")
    async with api_db.client(user) as c:
        resp = await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _INVALID_YAML},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 400
    assert resp.json()["detail"]["error"]["code"] == "AGENT_SPEC_INVALID"


@pytest.mark.asyncio
async def test_post_agent_plugin_invalid_spec_returns_400(api_db: ApiDb) -> None:
    """有效的YAML但无效的规范（错误的名称slug）→ 400。"""
    user, ws = await _admin_ws(api_db, "ap-post-badspec", "ap-post-badspec@example.com")
    async with api_db.client(user) as c:
        resp = await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _INVALID_SPEC},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 400
    assert resp.json()["detail"]["error"]["code"] == "AGENT_SPEC_INVALID"


# ---------------------------------------------------------------------------
# GET /agent-plugins/{name}
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_agent_plugin_by_name(api_db: ApiDb) -> None:
    """GET /{name} 返回正确的定义。"""
    user, ws = await _admin_ws(api_db, "ap-get-one", "ap-get-one@example.com")
    async with api_db.client(user) as c:
        await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
        resp = await c.get(
            "/api/v1/agent-plugins/test-agent",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200
    assert resp.json()["name"] == "test-agent"


@pytest.mark.asyncio
async def test_get_agent_plugin_not_found_returns_404(api_db: ApiDb) -> None:
    user, ws = await _admin_ws(api_db, "ap-get-404", "ap-get-404@example.com")
    async with api_db.client(user) as c:
        resp = await c.get(
            "/api/v1/agent-plugins/nonexistent-agent",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# PATCH /agent-plugins/{name}
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_patch_agent_plugin_updates_spec(api_db: ApiDb) -> None:
    """PATCH更新版本和YAML。"""
    user, ws = await _admin_ws(api_db, "ap-patch-ok", "ap-patch-ok@example.com")
    async with api_db.client(user) as c:
        await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
        resp = await c.patch(
            "/api/v1/agent-plugins/test-agent",
            json={"spec_yaml": _SPEC_V2},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["spec_version"] == "2.0.0"
    assert body["spec"]["version"] == "2.0.0"


@pytest.mark.asyncio
async def test_patch_agent_plugin_not_found_returns_404(api_db: ApiDb) -> None:
    user, ws = await _admin_ws(api_db, "ap-patch-404", "ap-patch-404@example.com")
    async with api_db.client(user) as c:
        resp = await c.patch(
            "/api/v1/agent-plugins/ghost-agent",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_patch_agent_plugin_viewer_returns_403(api_db: ApiDb) -> None:
    _user, ws = await _admin_ws(api_db, "ap-patch-viewer", "ap-patch-viewer-admin@example.com")
    viewer = await _viewer_in_ws(api_db, ws.id, "ap-patch-viewer@example.com")
    async with api_db.client(viewer) as c:
        resp = await c.patch(
            "/api/v1/agent-plugins/test-agent",
            json={"spec_yaml": _SPEC_V2},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# DELETE /agent-plugins/{name}
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_agent_plugin_deactivates(api_db: ApiDb) -> None:
    """DELETE软停用；后续GET返回404。"""
    user, ws = await _admin_ws(api_db, "ap-del-ok", "ap-del-ok@example.com")
    async with api_db.client(user) as c:
        await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
        del_resp = await c.delete(
            "/api/v1/agent-plugins/test-agent",
            headers={"X-Workspace-Id": ws.id},
        )
        get_resp = await c.get(
            "/api/v1/agent-plugins/test-agent",
            headers={"X-Workspace-Id": ws.id},
        )
    assert del_resp.status_code == 204
    assert get_resp.status_code == 404


@pytest.mark.asyncio
async def test_delete_agent_plugin_not_found_returns_404(api_db: ApiDb) -> None:
    user, ws = await _admin_ws(api_db, "ap-del-404", "ap-del-404@example.com")
    async with api_db.client(user) as c:
        resp = await c.delete(
            "/api/v1/agent-plugins/ghost",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_delete_agent_plugin_viewer_returns_403(api_db: ApiDb) -> None:
    _user, ws = await _admin_ws(api_db, "ap-del-viewer", "ap-del-viewer-admin@example.com")
    viewer = await _viewer_in_ws(api_db, ws.id, "ap-del-viewer@example.com")
    async with api_db.client(viewer) as c:
        resp = await c.delete(
            "/api/v1/agent-plugins/test-agent",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# 跨工作区隔离
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_agent_plugin_cross_workspace_isolation(api_db: ApiDb) -> None:
    """ws-A中注册的定义在ws-B中不可见。"""
    user_a, ws_a = await _admin_ws(api_db, "ap-iso-a", "ap-iso-a@example.com")
    user_b, ws_b = await _admin_ws(api_db, "ap-iso-b", "ap-iso-b@example.com")

    async with api_db.client(user_a) as c:
        await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws_a.id},
        )

    async with api_db.client(user_b) as c:
        resp = await c.get(
            "/api/v1/agent-plugins/test-agent",
            headers={"X-Workspace-Id": ws_b.id},
        )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 停用后重新注册
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reregister_after_delete_succeeds(api_db: ApiDb) -> None:
    """在删除后，可以再次注册相同名称（201）。"""
    user, ws = await _admin_ws(api_db, "ap-rereg", "ap-rereg@example.com")
    async with api_db.client(user) as c:
        await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
        await c.delete(
            "/api/v1/agent-plugins/test-agent",
            headers={"X-Workspace-Id": ws.id},
        )
        resp = await c.post(
            "/api/v1/agent-plugins",
            json={"spec_yaml": _SPEC_V1},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 201
    assert resp.json()["spec_version"] == "1.0.0"
