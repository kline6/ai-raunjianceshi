"""针对``POST /api/v1/generators/diff-select``的集成测试（M6-1）。

通过``api_db`` fixture与真实数据库交互。使用``mock``提供程序来执行LLM路径——激活``provider="mock"``的``LLMConfig``将为服务提供一个验证过的LLM。

覆盖范围：
- 无验证过的LLM：返回所有带有``selection_mode="fallback_full"``的用例。
- 验证过的mock LL：返回带有``selection_mode="llm"``的LLM选择的子集。
- diff_text超过50000个字符：400。
- 无用例的测试集：404。
- 未认证：401。
- 响应结构：``selected_case_ids``，``rationale``，``selection_mode``，``parsed_files_count``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_db.models.llm_config import LLMConfig
from divine_db.models.project import Project, Suite
from divine_shared.domain.enums import CaseSource, CaseStatus, Priority

if TYPE_CHECKING:
    import httpx
    from api_harness import ApiDb

# ---------------------------------------------------------------------------
# 辅助函数
# ---------------------------------------------------------------------------

_SIMPLE_DIFF = """\
--- a/src/auth.py
+++ b/src/auth.py
@@ -1,2 +1,4 @@
+def new_login(user, pwd):
+    return True
 pass
"""


async def _project_suite(api_db: ApiDb, ws_id: str, *, slug: str = "ds-proj") -> Suite:
    project = Project(workspace_id=ws_id, slug=slug, name="DiffSelect P")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="DS Suite", order=0)
    await api_db.add_all([suite])
    return suite


async def _add_cases(api_db: ApiDb, suite_id: str, workspace_id: str, count: int = 3) -> list[str]:
    """向``suite_id``插入``count``个最小化测试用例；返回它们的id。

    ``workspace_id``由``before_insert``监听器要求，该监听器从每个工作区的``TC``序列中分配``public_id``。
    """
    from divine_db.models.case import TestCase
    from divine_db.public_id import set_workspace_id

    cases: list[TestCase] = []
    for i in range(count):
        tc = TestCase(
            suite_id=suite_id,
            name=f"DS Case {i}",
            source=CaseSource.MANUAL,
            status=CaseStatus.ACTIVE,
            priority=Priority.P2,
        )
        set_workspace_id(tc, workspace_id)
        cases.append(tc)
    await api_db.add_all(cases)
    return [tc.id for tc in cases]


async def _activate_mock_llm(api_db: ApiDb, ws_id: str) -> None:
    """将``mock``注册为当前验证过的workspace LL"""
    await api_db.add_all(
        [
            LLMConfig(
                workspace_id=ws_id,
                provider="mock",
                model="mock-1",
                api_key_encrypted=None,
                config_json={},
                is_active=True,
            )
        ]
    )


async def _post(
    client: httpx.AsyncClient, ws_id: str, payload: dict[str, object]
) -> httpx.Response:
    return await client.post(
        "/api/v1/generators/diff-select",
        headers={"X-Workspace-Id": ws_id},
        json=payload,
    )


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_diff_select_without_llm_returns_full_suite(api_db: ApiDb) -> None:
    """未配置的LLM返回所有带有``fallback_full``的用例。"""
    user = await api_db.seed_user(email="ds-zero@example.com")
    ws = await api_db.member_workspace(user, slug="ds-zero-ws")
    suite = await _project_suite(api_db, ws.id, slug="ds-zero-proj")
    case_ids = await _add_cases(api_db, suite.id, ws.id, count=3)

    async with api_db.client(user, llm_ready=False) as c:
        resp = await _post(c, ws.id, {"suite_id": suite.id, "diff_text": _SIMPLE_DIFF})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["selection_mode"] == "fallback_full"
    assert set(body["selected_case_ids"]) == set(case_ids)
    assert body["rationale"] is None
    assert body["parsed_files_count"] == 1


@pytest.mark.asyncio
async def test_diff_select_ready_llm_returns_llm_selection(api_db: ApiDb) -> None:
    """验证过的mock LL返回``selection_mode="llm"``。"""
    user = await api_db.seed_user(email="ds-cloud@example.com")
    ws = await api_db.member_workspace(user, slug="ds-cloud-ws")
    suite = await _project_suite(api_db, ws.id, slug="ds-cloud-proj")
    case_ids = await _add_cases(api_db, suite.id, ws.id, count=4)
    await _activate_mock_llm(api_db, ws.id)

    async with api_db.client(user) as c:
        resp = await _post(c, ws.id, {"suite_id": suite.id, "diff_text": _SIMPLE_DIFF})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 模拟提供者回显非 JSON → 跳转到所有用例，但层级为 "llm"。
    assert body["selection_mode"] == "llm"
    # 所有用例 ID 均存在（模拟回退），但选择的列表有效。
    assert isinstance(body["selected_case_ids"], list)
    assert all(cid in case_ids for cid in body["selected_case_ids"])
    assert body["parsed_files_count"] == 1


@pytest.mark.asyncio
async def test_diff_select_parsed_files_count_reflects_diff(api_db: ApiDb) -> None:
    """``parsed_files_count``等于diff中触及的文件数量。"""
    user = await api_db.seed_user(email="ds-count@example.com")
    ws = await api_db.member_workspace(user, slug="ds-count-ws")
    suite = await _project_suite(api_db, ws.id, slug="ds-count-proj")
    await _add_cases(api_db, suite.id, ws.id, count=1)

    multi_file_diff = """\
--- a/a.py
+++ b/a.py
@@ -1 +1,2 @@
+def f(): pass
--- a/b.py
+++ b/b.py
@@ -1 +1,2 @@
+def g(): pass
"""
    async with api_db.client(user) as c:
        resp = await _post(c, ws.id, {"suite_id": suite.id, "diff_text": multi_file_diff})

    assert resp.status_code == 200, resp.text
    assert resp.json()["parsed_files_count"] == 2


@pytest.mark.asyncio
async def test_diff_select_diff_too_large_returns_400(api_db: ApiDb) -> None:
    """diff_text > 50000个字符 → HTTP 400。"""
    user = await api_db.seed_user(email="ds-large@example.com")
    ws = await api_db.member_workspace(user, slug="ds-large-ws")
    suite = await _project_suite(api_db, ws.id, slug="ds-large-proj")

    huge_diff = "+" + "x" * 50_001

    async with api_db.client(user) as c:
        resp = await _post(c, ws.id, {"suite_id": suite.id, "diff_text": huge_diff})

    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_diff_select_unknown_suite_returns_404(api_db: ApiDb) -> None:
    """无用例的测试集 → 404。"""
    user = await api_db.seed_user(email="ds-404@example.com")
    ws = await api_db.member_workspace(user, slug="ds-404-ws")
    # 创建一个测试集但不添加任何用例——服务将抛出SuiteNotFoundError。
    suite = await _project_suite(api_db, ws.id, slug="ds-404-proj")

    async with api_db.client(user) as c:
        resp = await _post(c, ws.id, {"suite_id": suite.id, "diff_text": _SIMPLE_DIFF})

    assert resp.status_code == 404, resp.text


@pytest.mark.asyncio
async def test_diff_select_nonexistent_suite_id_returns_404(api_db: ApiDb) -> None:
    """完全不存在的suite_id → 404。"""
    user = await api_db.seed_user(email="ds-nosuit@example.com")
    ws = await api_db.member_workspace(user, slug="ds-nosuit-ws")

    async with api_db.client(user) as c:
        resp = await _post(
            c,
            ws.id,
            {"suite_id": "nonexistentsuiteid00000000000000", "diff_text": _SIMPLE_DIFF},
        )

    assert resp.status_code == 404, resp.text


@pytest.mark.asyncio
async def test_diff_select_unauthenticated_returns_401(api_db: ApiDb) -> None:
    """无认证令牌 → 401。"""
    user = await api_db.seed_user(email="ds-unauth@example.com")
    ws = await api_db.member_workspace(user, slug="ds-unauth-ws")
    suite = await _project_suite(api_db, ws.id, slug="ds-unauth-proj")

    import httpx
    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport
    from divine_api.main import create_app

    app = create_app()
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/generators/diff-select",
                headers={"X-Workspace-Id": ws.id},
                json={"suite_id": suite.id, "diff_text": _SIMPLE_DIFF},
            )

    assert resp.status_code == 401, resp.text


@pytest.mark.asyncio
async def test_diff_select_empty_diff_without_llm_returns_all_cases(api_db: ApiDb) -> None:
    """没有LLM的空diff返回所有用例。"""
    user = await api_db.seed_user(email="ds-empty@example.com")
    ws = await api_db.member_workspace(user, slug="ds-empty-ws")
    suite = await _project_suite(api_db, ws.id, slug="ds-empty-proj")
    case_ids = await _add_cases(api_db, suite.id, ws.id, count=2)

    async with api_db.client(user, llm_ready=False) as c:
        resp = await _post(c, ws.id, {"suite_id": suite.id, "diff_text": ""})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body["selected_case_ids"]) == set(case_ids)
    assert body["parsed_files_count"] == 0
