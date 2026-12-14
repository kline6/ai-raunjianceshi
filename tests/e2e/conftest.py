"""M1c DoD 烟雾端到端测试集（计划 §Task 22）的 fixtures。

这些 fixtures 驱动测试针对一个 **live** 的 docker-compose 堆栈进行 —— 预期 ``api`` + ``runner`` + ``postgres`` + ``redis`` + ``minio`` + ``e2e-nginx`` 服务已经运行。正常的 ``pytest`` 运行会跳过这个目录，因为每个测试都标记了 ``@pytest.mark.e2e``，默认选择器会排除这个标记。CI 会在 ``.github/workflows/m1c-e2e.yml`` 中显式启动堆栈，然后运行 ``pytest -m e2e``。

fixtures 故意不导入应用代码（没有 ``divine_api``/``divine_db`` 导入）—— 测试是一个对部署的 HTTP+WS 表面的黑盒探测。数据库填充通过原始的 ``asyncpg`` 进行，即使内部包 API 发生变化，测试框架也能继续工作。

环境变量覆盖
---------------------
* ``DIVINE_E2E_API_URL`` — api 容器的基础 URL（默认值 ``http://localhost:4000``）。
* ``DIVINE_E2E_WS_URL`` — WebSocket 网关的基础 URL（默认值 ``ws://localhost:4000``）。
* ``DIVINE_E2E_NGINX_URL`` — playwright-mcp 步骤驱动的静态测试页面的 URL（默认值在 docker 内部为 ``http://e2e-nginx:80``，在主机上为 ``http://localhost:8090``）。
* ``DIVINE_DATABASE_URL`` — 用于直接填充测试用例到 Postgres 的 asyncpg URL（默认值 ``postgresql+asyncpg://divine:divine@localhost:5432/divine``）。
* ``DIVINE_AUTH_SECRET`` — 必须与 api 容器的密钥匹配，以便测试生成的 JWT 能验证。
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

import pytest
import pytest_asyncio

if TYPE_CHECKING:
    from httpx import AsyncClient


# 默认值针对主机机器上的docker-compose堆栈工作。
_DEFAULT_API_URL = "http://localhost:4000"
_DEFAULT_WS_URL = "ws://localhost:4000"
_DEFAULT_NGINX_URL = "http://localhost:8090"
_DEFAULT_DB_URL = "postgresql+asyncpg://divine:divine@localhost:5432/divine"


def _env(name: str, default: str) -> str:
    """返回 ``os.environ[name]`` 或者未设置/为空时返回 ``default``."""
    value = os.environ.get(name)
    return value if value else default


@pytest.fixture(scope="session")
def api_base_url() -> str:
    """api 容器暴露在主机上的基础 URL，端口 4000。"""
    return _env("DIVINE_E2E_API_URL", _DEFAULT_API_URL)


@pytest.fixture(scope="session")
def ws_base_url() -> str:
    """WebSocket 网关的基础 URL（与 api 同一主机，``ws://`` 方案）。"""
    return _env("DIVINE_E2E_WS_URL", _DEFAULT_WS_URL)


@pytest.fixture(scope="session")
def nginx_test_page_url() -> str:
    """由 ``e2e-nginx`` compose 服务提供的静态测试页面的 URL。

    在 docker-compose 内部，此 URL 解析为 ``http://e2e-nginx``（服务 DNS）。从主机（本地调试）出发，该服务发布端口 ``8090``。
    """
    return _env("DIVINE_E2E_NGINX_URL", _DEFAULT_NGINX_URL)


@pytest.fixture(scope="session")
def database_url() -> str:
    """用于直接填充测试用例到 Postgres 的 asyncpg URL。"""
    return _env("DIVINE_DATABASE_URL", _DEFAULT_DB_URL)


@pytest_asyncio.fixture
async def seeded_case(database_url: str, nginx_test_page_url: str) -> dict[str, str]:
    """插入一个工作区 + 项目 + 测试集 + 用例 + 5 个 playwright-mcp 步骤。

    返回 ``{user_id, workspace_id, project_id, case_id}``，键名为稳定的名称，以便端到端测试可以驱动创建运行 + WebSocket 订阅流程。每次运行的填充都是幂等的（行被打上新的 CUID 标签），因此重跑不会在全局唯一的列如 ``test_cases.public_id`` 上发生冲突。
    """
    import json as _json

    import asyncpg

    # asyncpg期望一个普通的`postgres://`DSN（无SQLAlchemy +asyncpg后缀）。
    dsn = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    user_id = str(uuid.uuid4())
    workspace_id = _cuid_like()
    project_id = _cuid_like()
    suite_id = _cuid_like()
    case_id = _cuid_like()
    suffix = uuid.uuid4().hex[:8]

    steps_payload = _playwright_steps(nginx_test_page_url)

    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(
            "INSERT INTO users (id, email, hashed_password, is_active, is_superuser, "
            "is_verified, name) VALUES ($1, $2, $3, true, false, true, $4)",
            uuid.UUID(user_id),
            f"e2e-{suffix}@divine.local",
            "x",  # 不是真实的凭证 — 测试专用占位符
            "E2E Smoke User",
        )
        await conn.execute(
            "INSERT INTO workspaces (id, slug, name, region, mcp_routing_overrides) "
            "VALUES ($1, $2, $3, $4, $5::jsonb)",
            workspace_id,
            f"e2e-{suffix}",
            f"E2E Workspace {suffix}",
            "ap-southeast-1",
            "{}",
        )
        await conn.execute(
            "INSERT INTO llm_configs (id, workspace_id, provider, model, config_json, "
            "is_active, last_validated_at) VALUES ($1, $2, 'mock', 'mock-1', $3::jsonb, true, now())",
            _cuid_like(),
            workspace_id,
            "{}",
        )
        await conn.execute(
            "INSERT INTO memberships (id, workspace_id, user_id, role) VALUES ($1, $2, $3, 'OWNER')",
            _cuid_like(),
            workspace_id,
            uuid.UUID(user_id),
        )
        await conn.execute(
            "INSERT INTO projects (id, workspace_id, slug, name, default_mcp_routing) "
            "VALUES ($1, $2, $3, $4, $5::jsonb)",
            project_id,
            workspace_id,
            f"e2e-proj-{suffix}",
            "E2E Project",
            "{}",
        )
        await conn.execute(
            'INSERT INTO suites (id, project_id, name, "order", mcp_routing_overrides) '
            "VALUES ($1, $2, $3, 0, $4::jsonb)",
            suite_id,
            project_id,
            "E2E Suite",
            "{}",
        )
        await conn.execute(
            # workspace_id + title 是 NOT NULL 列，由 ORM 默认值和一个 before_insert
            # 监听器填充；这个原始种子绕过了 ORM，因此两者都必须显式提供
            # （title 的默认值是 Python 侧的，而不是 DB 的 server_default）。
            "INSERT INTO test_cases (id, suite_id, workspace_id, public_id, name, title, source, "
            "status, priority, order_in_suite) VALUES ($1, $2, $3, $4, $5, $6, 'MANUAL', 'ACTIVE', 'P2', 0)",
            case_id,
            suite_id,
            workspace_id,
            f"TC-E2E-{suffix.upper()}",
            "Smoke flow",
            "Smoke flow",
        )
        for idx, step in enumerate(steps_payload, start=1):
            await conn.execute(
                'INSERT INTO test_steps (id, case_id, "order", action, expected, '
                "mcp_provider, target_kind, code) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
                _cuid_like(),
                case_id,
                idx,
                step["action"],
                step["expected"],
                step["mcp_provider"],
                step["target_kind"],
                _json.dumps(step["code"]),
            )
    finally:
        await conn.close()

    return {
        "user_id": user_id,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "case_id": case_id,
    }


@pytest_asyncio.fixture
async def auth_token(seeded_case: dict[str, str]) -> str:
    """通过应用配置的策略生成一个真实的 FastAPI-Users JWT."""
    from divine_api.auth.manager import get_jwt_strategy

    strategy = get_jwt_strategy()
    return await strategy.write_token(_TokenSubject(seeded_case["user_id"]))  # type: ignore[arg-type]


@pytest_asyncio.fixture
async def api_client(
    api_base_url: str, auth_token: str, seeded_case: dict[str, str]
) -> AsyncIterator[AsyncClient]:
    """httpx ``AsyncClient`` 绑定到 live api，带有会话 cookie 和 workspace 头."""
    from httpx import AsyncClient

    headers = {
        "X-Workspace-Id": seeded_case["workspace_id"],
    }
    cookies = {"divine_session": auth_token}
    async with AsyncClient(
        base_url=api_base_url,
        headers=headers,
        cookies=cookies,
        timeout=30.0,
    ) as c:
        yield c


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _TokenSubject:
    """``JWTStrategy.write_token`` 的最小鸭子类型（仅读取 ``.id``）。"""

    def __init__(self, user_id: str) -> None:
        self.id = user_id


def _cuid_like() -> str:
    """返回一个 25 个字符的 lowercase id，符合项目的 CUID 列。

    该 id 列是 ``TEXT``，由应用代码约束，而不是由模式约束，因此任何符合形状的唯一字符串都可以作为冒烟测试的种子。
    """
    return "c" + uuid.uuid4().hex[:24]


def _playwright_steps(nginx_url: str) -> list[dict[str, object]]:
    """冒烟运行执行的五个 playwright-mcp 步骤。

    上游 ``@playwright/mcp`` 已移除原始选择器，转而使用来自 ``browser_snapshot`` 的无障碍引用。元素绑定工具（点击 / 输入 / 悬停）现在需要一个 ``ref``，冒烟运行无法预先计算，因此此种子使用五个无元素工具，这些工具在最近的上游版本中共享稳定的输入模式：``browser_navigate``（仅 url）+ ``browser_take_screenshot``（可选 ``fullPage``）。目标是端到端地测试编排器 + MCP 池 + WS 事件分发，而不是验证每个浏览器工具的输入形状。
    """
    return [
        {
            "action": "Navigate",
            "expected": "Page loads",
            "mcp_provider": "playwright-mcp",
            "target_kind": "FE_WEB",
            "code": {"tool": "browser_navigate", "arguments": {"url": nginx_url}},
        },
        {
            "action": "Screenshot",
            "expected": "captured",
            "mcp_provider": "playwright-mcp",
            "target_kind": "FE_WEB",
            "code": {"tool": "browser_take_screenshot", "arguments": {"fullPage": True}},
        },
        {
            "action": "Navigate (reload)",
            "expected": "Page loads",
            "mcp_provider": "playwright-mcp",
            "target_kind": "FE_WEB",
            "code": {"tool": "browser_navigate", "arguments": {"url": nginx_url}},
        },
        {
            "action": "Screenshot (post-reload)",
            "expected": "captured",
            "mcp_provider": "playwright-mcp",
            "target_kind": "FE_WEB",
            "code": {"tool": "browser_take_screenshot", "arguments": {"fullPage": False}},
        },
        {
            "action": "Navigate (final)",
            "expected": "Page loads",
            "mcp_provider": "playwright-mcp",
            "target_kind": "FE_WEB",
            "code": {"tool": "browser_navigate", "arguments": {"url": nginx_url}},
        },
    ]
