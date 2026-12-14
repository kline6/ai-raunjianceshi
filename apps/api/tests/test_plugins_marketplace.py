"""插件市场端点的集成测试（M9-4）。

通过 ``api_db`` fixture 使用实际的数据库（DIVINE_DATABASE_URL）。
市场 GET 端点是公开的（无需认证）。
POST 需要 ADMIN/OWNER 角色。

注意：``api_db`` fixture 在每次测试前会清空所有表，因此迁移种子数据在测试运行时不存在。需要验证种子数据的测试必须通过种子辅助程序插入这些数据。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from api_harness import ApiDb
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

# ---------------------------------------------------------------------------
# 帮助函数
# ---------------------------------------------------------------------------


async def _seed_manifests(session: AsyncSession) -> None:
    """插入四个示例清单，它们与迁移种子数据镜像一致。"""
    from divine_db.ids import new_id
    from divine_db.models.plugin_manifest import PluginManifest

    manifests = [
        PluginManifest(
            id=new_id(),
            name="divine-xray-reporter",
            display_name="XRay Test Reporter",
            description="Submit results to Xray",
            version="1.0.0",
            plugin_type="reporter",
            author="Divine Community",
            homepage_url="https://github.com/kline/divine-xray-reporter",
            install_command="pip install divine-xray-reporter",
            is_official=False,
            is_community=True,
        ),
        PluginManifest(
            id=new_id(),
            name="divine-qtest-reporter",
            display_name="qTest Reporter",
            description="Push results to qTest Manager",
            version="1.0.0",
            plugin_type="reporter",
            author="Divine Community",
            homepage_url="https://github.com/kline/divine-qtest-reporter",
            install_command="pip install divine-qtest-reporter",
            is_official=False,
            is_community=True,
        ),
        PluginManifest(
            id=new_id(),
            name="divine-asana-adapter",
            display_name="Asana Integration Adapter",
            description="Create Asana tasks from defects",
            version="1.0.0",
            plugin_type="integration_adapter",
            author="Divine Community",
            homepage_url="https://github.com/kline/divine-asana-adapter",
            install_command="pip install divine-asana-adapter",
            is_official=False,
            is_community=True,
        ),
        PluginManifest(
            id=new_id(),
            name="divine-clickup-adapter",
            display_name="ClickUp Integration Adapter",
            description="Create ClickUp tasks from defects",
            version="1.0.0",
            plugin_type="integration_adapter",
            author="Divine Community",
            homepage_url="https://github.com/kline/divine-clickup-adapter",
            install_command="pip install divine-clickup-adapter",
            is_official=False,
            is_community=True,
        ),
    ]
    for m in manifests:
        session.add(m)
    await session.commit()


# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def seeded_anon_client(api_db: ApiDb) -> AsyncGenerator[AsyncClient, None]:
    """带有预填充插件清单的匿名客户端。"""
    async with api_db.maker() as session:
        await _seed_manifests(session)
    async with api_db.client(None) as c:
        yield c


@pytest_asyncio.fixture
async def anon_client(api_db: ApiDb) -> AsyncGenerator[AsyncClient, None]:
    """生成一个未认证的 httpx 客户端（匿名用户）。"""
    async with api_db.client(None) as c:
        yield c


@pytest_asyncio.fixture
async def admin_client(api_db: ApiDb) -> AsyncGenerator[AsyncClient, None]:
    """生成一个作为工作区 ADMIN 认证的 httpx 客户端。"""
    from divine_shared.domain.enums import Role

    user = await api_db.seed_user(email="admin@example.com", name="Admin User")
    workspace = await api_db.seed_workspace(slug="test-ws", name="Test Workspace")
    await api_db.seed_membership(user_id=user.id, workspace_id=workspace.id, role=Role.ADMIN)

    async with api_db.client(user) as c:
        c.headers["x-workspace-id"] = workspace.id
        yield c


@pytest_asyncio.fixture
async def seeded_admin_client(api_db: ApiDb) -> AsyncGenerator[AsyncClient, None]:
    """ADMIN客户端，插件元数据已预置。"""
    from divine_shared.domain.enums import Role

    user = await api_db.seed_user(email="admin2@example.com", name="Admin User 2")
    workspace = await api_db.seed_workspace(slug="test-ws-2", name="Test Workspace 2")
    await api_db.seed_membership(user_id=user.id, workspace_id=workspace.id, role=Role.ADMIN)
    async with api_db.maker() as session:
        await _seed_manifests(session)
    async with api_db.client(user) as c:
        c.headers["x-workspace-id"] = workspace.id
        yield c


@pytest_asyncio.fixture
async def viewer_client(api_db: ApiDb) -> AsyncGenerator[AsyncClient, None]:
    """生成一个以VIEWER身份认证的httpx客户端（非ADMIN）。"""
    from divine_shared.domain.enums import Role

    user = await api_db.seed_user(email="viewer@example.com", name="Viewer User")
    workspace = await api_db.seed_workspace(slug="viewer-ws", name="Viewer Workspace")
    await api_db.seed_membership(user_id=user.id, workspace_id=workspace.id, role=Role.VIEWER)

    async with api_db.client(user) as c:
        c.headers["x-workspace-id"] = workspace.id
        yield c


# ---------------------------------------------------------------------------
# GET /api/v1/plugins/marketplace  — 由 fixture 种子
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_marketplace_list_returns_seeded_plugins(seeded_anon_client) -> None:  # type: ignore[no-untyped-def]
    """列表中必须出现四个预置的插件元数据。"""
    resp = await seeded_anon_client.get("/api/v1/plugins/marketplace")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    names = {p["name"] for p in data}
    assert "divine-xray-reporter" in names
    assert "divine-qtest-reporter" in names
    assert "divine-asana-adapter" in names
    assert "divine-clickup-adapter" in names


@pytest.mark.asyncio
async def test_marketplace_list_filter_by_type(seeded_anon_client) -> None:  # type: ignore[no-untyped-def]
    """根据plugin_type过滤必须只返回匹配的条目。"""
    resp = await seeded_anon_client.get("/api/v1/plugins/marketplace?plugin_type=reporter")
    assert resp.status_code == 200
    data = resp.json()
    assert all(p["plugin_type"] == "reporter" for p in data)
    names = {p["name"] for p in data}
    assert "divine-xray-reporter" in names
    assert "divine-qtest-reporter" in names
    assert "divine-asana-adapter" not in names


@pytest.mark.asyncio
async def test_marketplace_list_no_auth_required(seeded_anon_client) -> None:  # type: ignore[no-untyped-def]
    """GET /marketplace 必须无需任何认证头即可工作。"""
    resp = await seeded_anon_client.get("/api/v1/plugins/marketplace")
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_marketplace_list_empty_when_nothing_seeded(anon_client) -> None:  # type: ignore[no-untyped-def]
    """没有预置数据时列表必须为空（不应返回500错误）。"""
    resp = await anon_client.get("/api/v1/plugins/marketplace")
    assert resp.status_code == 200
    assert resp.json() == []


# ---------------------------------------------------------------------------
# GET /api/v1/plugins/marketplace/{name}
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_marketplace_get_by_name(seeded_anon_client) -> None:  # type: ignore[no-untyped-def]
    resp = await seeded_anon_client.get("/api/v1/plugins/marketplace/divine-xray-reporter")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "divine-xray-reporter"
    assert data["plugin_type"] == "reporter"
    assert "install_command" in data


@pytest.mark.asyncio
async def test_marketplace_get_not_found(anon_client) -> None:  # type: ignore[no-untyped-def]
    resp = await anon_client.get("/api/v1/plugins/marketplace/does-not-exist")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# POST /api/v1/plugins/marketplace
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_submit_plugin_requires_auth(anon_client) -> None:  # type: ignore[no-untyped-def]
    """未认证的POST请求必须被拒绝。"""
    resp = await anon_client.post(
        "/api/v1/plugins/marketplace",
        json={
            "name": "anon-plugin",
            "display_name": "Anon Plugin",
            "version": "1.0.0",
            "plugin_type": "reporter",
        },
    )
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_submit_plugin_requires_admin(viewer_client) -> None:  # type: ignore[no-untyped-def]
    """VIEWER角色不允许提交插件。"""
    resp = await viewer_client.post(
        "/api/v1/plugins/marketplace",
        json={
            "name": "viewer-plugin",
            "display_name": "Viewer Plugin",
            "version": "1.0.0",
            "plugin_type": "reporter",
        },
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_submit_plugin_admin_creates_entry(admin_client) -> None:  # type: ignore[no-untyped-def]
    """ADMIN可以提交一个新的插件元数据，该元数据变得可检索。"""
    payload = {
        "name": "my-custom-reporter",
        "display_name": "My Custom Reporter",
        "description": "A test reporter plugin",
        "version": "0.9.0",
        "plugin_type": "reporter",
        "author": "test-author",
        "homepage_url": "https://example.com/my-reporter",
        "install_command": "pip install my-custom-reporter",
    }
    resp = await admin_client.post("/api/v1/plugins/marketplace", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "my-custom-reporter"
    assert data["is_community"] is True
    assert data["is_official"] is False
    assert "id" in data

    # 必须可以通过名称检索
    get_resp = await admin_client.get(f"/api/v1/plugins/marketplace/{data['name']}")
    assert get_resp.status_code == 200


@pytest.mark.asyncio
async def test_submit_duplicate_plugin_returns_409(seeded_admin_client) -> None:  # type: ignore[no-untyped-def]
    """提交一个已存在的插件名称必须返回409。"""
    payload = {
        "name": "divine-xray-reporter",  # 由 fixture 初始化
        "display_name": "Duplicate XRay",
        "version": "9.9.9",
        "plugin_type": "reporter",
    }
    resp = await seeded_admin_client.post("/api/v1/plugins/marketplace", json=payload)
    assert resp.status_code == 409


# ---------------------------------------------------------------------------
# GET /api/v1/plugins/reporters
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reporters_list(anon_client) -> None:  # type: ignore[no-untyped-def]
    """报告列表必须包含捆绑的XRay和qTest报告器。"""
    resp = await anon_client.get("/api/v1/plugins/reporters")
    assert resp.status_code == 200
    data = resp.json()
    names = {r["name"] for r in data}
    assert "xray" in names
    assert "qtest" in names


# ---------------------------------------------------------------------------
# GET /api/v1/plugins/integration-adapters
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_integration_adapters_list(anon_client) -> None:  # type: ignore[no-untyped-def]
    """集成适配器列表必须包含Asana和ClickUp。"""
    resp = await anon_client.get("/api/v1/plugins/integration-adapters")
    assert resp.status_code == 200
    data = resp.json()
    kinds = {a["kind"] for a in data}
    assert "asana" in kinds
    assert "clickup" in kinds


# ---------------------------------------------------------------------------
# GET /api/v1/plugins/mcp-providers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_providers_list_returns_list(anon_client) -> None:  # type: ignore[no-untyped-def]
    """MCP提供者端点必须返回一个列表（当未安装插件时，列表为空是允许的）。"""
    resp = await anon_client.get("/api/v1/plugins/mcp-providers")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)
