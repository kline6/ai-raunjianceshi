"""M1d-6 — 需求 + 关联关系 CRUD 写入端点测试（docs/API.md §3.7）。

涵盖 ``POST /requirements``, ``PATCH /requirements/:id``,
``DELETE /requirements/:id``, ``POST /requirements/:id/restore``,
``POST /requirements/:id/links`` 和 ``DELETE /requirements/:id/links/:case_id``。

每个测试仅执行一个验收标准，从计划-05b 开始，先测试成功路径，
然后测试跨工作区的 ``CROSS_WORKSPACE_LINK`` 400，重复 POST 关联关系，
恢复操作，软删除的幂等性，角色门禁 403，以及审计 / 工作区事件结构。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select
from divine_db.models.audit import AuditLog
from divine_db.models.case import TestCase
from divine_db.models.project import Project, Suite
from divine_db.models.requirement import Requirement, RequirementLink
from divine_shared.domain.enums import CaseSource, Role

if TYPE_CHECKING:
    from api_harness import ApiDb


# ---------------------------------------------------------------------------
# 夹具辅助
# ---------------------------------------------------------------------------


async def _project(api_db: ApiDb, ws_id: str, *, slug: str = "rw-proj") -> Project:
    """在 ``ws_id`` 下初始化一个项目并返回持久化的行。"""
    proj = Project(workspace_id=ws_id, slug=slug, name="P")
    await api_db.add_all([proj])
    return proj


async def _suite_and_case(api_db: ApiDb, project: Project, *, case_public_id: str) -> TestCase:
    """在 ``project`` 下初始化一个测试集 + 一个测试用例并返回用例行。"""
    suite = Suite(project_id=project.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(
        suite_id=suite.id,
        public_id=case_public_id,
        name="case",
        source=CaseSource.MANUAL,
    )
    await api_db.add_all([case])
    return case


# ---------------------------------------------------------------------------
# POST /requirements
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_post_requirement_uses_REQ_public_id_from_helper(api_db: ApiDb) -> None:
    """首次在新工作区创建时分配 ``REQ-1``；第二次分配 ``REQ-2``。"""
    user = await api_db.seed_user(email="req-pub@example.com")
    ws = await api_db.member_workspace(user, slug="req-pub-ws")
    proj = await _project(api_db, ws.id)

    async with api_db.client(user) as c:
        first = await c.post(
            "/api/v1/requirements",
            json={"projectId": proj.id, "title": "Login spec"},
            headers={"X-Workspace-Id": ws.id},
        )
        assert first.status_code == 201, first.text
        first_body = first.json()
        assert first_body["public_id"].startswith("REQ-")
        suffix = int(first_body["public_id"].split("-")[1])
        assert suffix >= 1

        second = await c.post(
            "/api/v1/requirements",
            json={"projectId": proj.id, "title": "Second"},
            headers={"X-Workspace-Id": ws.id},
        )
        assert second.status_code == 201, second.text
        second_suffix = int(second.json()["public_id"].split("-")[1])
        assert second_suffix == suffix + 1


@pytest.mark.asyncio
async def test_post_requirement_cross_workspace_project_id_returns_404(api_db: ApiDb) -> None:
    """另一个工作区中的项目 → 404（不是 403），以避免枚举漏洞。"""
    user = await api_db.seed_user(email="req-xws@example.com")
    ws = await api_db.member_workspace(user, slug="req-xws-ws")
    other = await api_db.seed_workspace(slug="req-xws-other", name="Other")
    foreign = await _project(api_db, other.id, slug="req-xws-foreign")

    async with api_db.client(user) as c:
        resp = await c.post(
            "/api/v1/requirements",
            json={"projectId": foreign.id, "title": "x"},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_post_requirement_role_VIEWER_returns_403(api_db: ApiDb) -> None:
    """VIEWER 无法根据 docs/API.md 中的角色门禁创建需求."""
    user = await api_db.seed_user(email="req-viewer@example.com")
    ws = await api_db.seed_workspace(slug="req-viewer-ws", name="ViewerWs")
    await api_db.seed_membership(workspace_id=ws.id, user_id=user.id, role=Role.VIEWER)
    proj = await _project(api_db, ws.id)

    async with api_db.client(user) as c:
        resp = await c.post(
            "/api/v1/requirements",
            json={"projectId": proj.id, "title": "x"},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_post_requirement_writes_audit_and_ws_event(api_db: ApiDb) -> None:
    """创建写入一个 ``requirement.created`` 审计行（测试中 WS 发布者为无操作）。"""
    user = await api_db.seed_user(email="req-audit@example.com")
    ws = await api_db.member_workspace(user, slug="req-audit-ws")
    proj = await _project(api_db, ws.id)

    async with api_db.client(user) as c:
        resp = await c.post(
            "/api/v1/requirements",
            json={"projectId": proj.id, "title": "audited"},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 201
    async with api_db.maker() as session:
        rows = (await session.scalars(select(AuditLog).where(AuditLog.workspace_id == ws.id))).all()
    actions = {r.action for r in rows}
    assert "requirement.created" in actions


# ---------------------------------------------------------------------------
# PATCH /requirements/:id
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_patch_requirement_updates_title_description(api_db: ApiDb) -> None:
    """PATCH 只应用发送的字段； ``public_id`` + 项目保持不变。"""
    user = await api_db.seed_user(email="req-patch@example.com")
    ws = await api_db.member_workspace(user, slug="req-patch-ws")
    proj = await _project(api_db, ws.id)
    req = Requirement(project_id=proj.id, public_id="REQ-P1", title="orig")
    await api_db.add_all([req])

    async with api_db.client(user) as c:
        resp = await c.patch(
            f"/api/v1/requirements/{req.id}",
            json={"title": "renamed", "description": "now described"},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["title"] == "renamed"
    assert body["description"] == "now described"
    assert body["public_id"] == "REQ-P1"


@pytest.mark.asyncio
async def test_patch_requirement_role_VIEWER_403(api_db: ApiDb) -> None:
    """VIEWER 无法 PATCH。"""
    user = await api_db.seed_user(email="req-viewer-patch@example.com")
    ws = await api_db.seed_workspace(slug="req-viewer-patch-ws", name="ViewerWs")
    await api_db.seed_membership(workspace_id=ws.id, user_id=user.id, role=Role.VIEWER)
    proj = await _project(api_db, ws.id)
    req = Requirement(project_id=proj.id, public_id="REQ-P2", title="x")
    await api_db.add_all([req])

    async with api_db.client(user) as c:
        resp = await c.patch(
            f"/api/v1/requirements/{req.id}",
            json={"title": "x"},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_patch_requirement_cross_workspace_returns_404(api_db: ApiDb) -> None:
    """另一个工作区中的需求是不可见的 —— PATCH 返回 404。"""
    user = await api_db.seed_user(email="req-xws-patch@example.com")
    ws = await api_db.member_workspace(user, slug="req-xws-patch-ws")
    other = await api_db.seed_workspace(slug="req-xws-patch-other", name="O")
    foreign_proj = await _project(api_db, other.id, slug="req-xws-patch-p")
    foreign_req = Requirement(project_id=foreign_proj.id, public_id="REQ-XWS", title="x")
    await api_db.add_all([foreign_req])

    async with api_db.client(user) as c:
        resp = await c.patch(
            f"/api/v1/requirements/{foreign_req.id}",
            json={"title": "x"},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /requirements/:id + restore
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_requirement_soft_deletes_and_then_404(api_db: ApiDb) -> None:
    """DELETE → 204；后续 GET → 404；重新 DELETE → 404（幂等语义）。"""
    user = await api_db.seed_user(email="req-del@example.com")
    ws = await api_db.member_workspace(user, slug="req-del-ws")
    proj = await _project(api_db, ws.id)
    req = Requirement(project_id=proj.id, public_id="REQ-D1", title="delme")
    await api_db.add_all([req])

    async with api_db.client(user) as c:
        first = await c.delete(
            f"/api/v1/requirements/{req.id}",
            headers={"X-Workspace-Id": ws.id},
        )
        assert first.status_code == 204, first.text
        get_after = await c.get(f"/api/v1/requirements/{req.id}", headers={"X-Workspace-Id": ws.id})
        assert get_after.status_code == 404
        second = await c.delete(
            f"/api/v1/requirements/{req.id}",
            headers={"X-Workspace-Id": ws.id},
        )
        assert second.status_code == 404


@pytest.mark.asyncio
async def test_restore_requirement_clears_tombstone(api_db: ApiDb) -> None:
    """POST /restore 重新激活已删除行并使其再次可见。"""
    user = await api_db.seed_user(email="req-rest@example.com")
    ws = await api_db.member_workspace(user, slug="req-rest-ws")
    proj = await _project(api_db, ws.id)
    req = Requirement(project_id=proj.id, public_id="REQ-R1", title="restoreme")
    await api_db.add_all([req])

    async with api_db.client(user) as c:
        d = await c.delete(
            f"/api/v1/requirements/{req.id}",
            headers={"X-Workspace-Id": ws.id},
        )
        assert d.status_code == 204
        r = await c.post(
            f"/api/v1/requirements/{req.id}/restore",
            headers={"X-Workspace-Id": ws.id},
        )
        assert r.status_code == 204
        # 恢复可见。
        g = await c.get(f"/api/v1/requirements/{req.id}", headers={"X-Workspace-Id": ws.id})
        assert g.status_code == 200


@pytest.mark.asyncio
async def test_list_excludes_soft_deleted(api_db: ApiDb) -> None:
    """``GET /requirements?projectId=...`` 默认过滤已删除行。"""
    user = await api_db.seed_user(email="req-list@example.com")
    ws = await api_db.member_workspace(user, slug="req-list-ws")
    proj = await _project(api_db, ws.id)
    alive = Requirement(project_id=proj.id, public_id="REQ-L1", title="alive")
    dead = Requirement(project_id=proj.id, public_id="REQ-L2", title="dead")
    await api_db.add_all([alive, dead])

    async with api_db.client(user) as c:
        # 软删除一行。
        await c.delete(f"/api/v1/requirements/{dead.id}", headers={"X-Workspace-Id": ws.id})
        resp = await c.get(
            f"/api/v1/requirements?projectId={proj.id}",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200
    items = resp.json()["items"]
    pubs = {it["public_id"] for it in items}
    assert "REQ-L1" in pubs
    assert "REQ-L2" not in pubs


# ---------------------------------------------------------------------------
# POST /requirements/:id/links (+ CROSS_WORKSPACE_LINK)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_post_link_same_workspace_creates_join_row(api_db: ApiDb) -> None:
    """链接到同一工作区的用例 → 201 + 数据库中的一个 ``RequirementLink`` 行。"""
    user = await api_db.seed_user(email="req-link@example.com")
    ws = await api_db.member_workspace(user, slug="req-link-ws")
    proj = await _project(api_db, ws.id)
    case = await _suite_and_case(api_db, proj, case_public_id="TC-LL1")
    req = Requirement(project_id=proj.id, public_id="REQ-LL1", title="needs cov")
    await api_db.add_all([req])

    async with api_db.client(user) as c:
        resp = await c.post(
            f"/api/v1/requirements/{req.id}/links",
            json={"testCaseId": case.id},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 201, resp.text

    async with api_db.maker() as session:
        rows = (
            await session.scalars(
                select(RequirementLink).where(RequirementLink.requirement_id == req.id)
            )
        ).all()
    assert len(rows) == 1
    assert rows[0].case_id == case.id


@pytest.mark.asyncio
async def test_post_link_cross_workspace_returns_400_CROSS_WORKSPACE_LINK(
    api_db: ApiDb,
) -> None:
    """用例位于不同的工作区 → 400，包含两个工作区 ID。"""
    user = await api_db.seed_user(email="req-xlink@example.com")
    ws = await api_db.member_workspace(user, slug="req-xlink-ws")
    proj = await _project(api_db, ws.id)
    req = Requirement(project_id=proj.id, public_id="REQ-X1", title="local")
    await api_db.add_all([req])
    # 用例存在于外部工作区。
    other = await api_db.seed_workspace(slug="req-xlink-other", name="O")
    foreign_proj = await _project(api_db, other.id, slug="req-xlink-foreign")
    foreign_case = await _suite_and_case(api_db, foreign_proj, case_public_id="TC-XL1")

    async with api_db.client(user) as c:
        resp = await c.post(
            f"/api/v1/requirements/{req.id}/links",
            json={"testCaseId": foreign_case.id},
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 400, resp.text
    envelope = resp.json()["detail"]["error"]
    assert envelope["code"] == "CROSS_WORKSPACE_LINK"
    assert envelope["details"]["requirementWorkspaceId"] == ws.id
    assert envelope["details"]["caseWorkspaceId"] == other.id


@pytest.mark.asyncio
async def test_post_link_idempotent_re_post(api_db: ApiDb) -> None:
    """POST 链接两次 → 第二次是无操作（同一行，无 IntegrityError）。"""
    user = await api_db.seed_user(email="req-idemp@example.com")
    ws = await api_db.member_workspace(user, slug="req-idemp-ws")
    proj = await _project(api_db, ws.id)
    case = await _suite_and_case(api_db, proj, case_public_id="TC-ID1")
    req = Requirement(project_id=proj.id, public_id="REQ-ID1", title="x")
    await api_db.add_all([req])

    async with api_db.client(user) as c:
        first = await c.post(
            f"/api/v1/requirements/{req.id}/links",
            json={"testCaseId": case.id},
            headers={"X-Workspace-Id": ws.id},
        )
        assert first.status_code == 201
        second = await c.post(
            f"/api/v1/requirements/{req.id}/links",
            json={"testCaseId": case.id},
            headers={"X-Workspace-Id": ws.id},
        )
        assert second.status_code == 201
        assert first.json()["id"] == second.json()["id"]

    async with api_db.maker() as session:
        rows = (
            await session.scalars(
                select(RequirementLink).where(RequirementLink.requirement_id == req.id)
            )
        ).all()
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_get_requirement_returns_linked_case_public_ids(api_db: ApiDb) -> None:
    """``GET /requirements/:id`` 在链接写入后显示链接用例的公共 ID。"""
    user = await api_db.seed_user(email="req-getlinks@example.com")
    ws = await api_db.member_workspace(user, slug="req-getlinks-ws")
    proj = await _project(api_db, ws.id)
    case = await _suite_and_case(api_db, proj, case_public_id="TC-GL1")
    req = Requirement(project_id=proj.id, public_id="REQ-GL1", title="x")
    await api_db.add_all([req])

    async with api_db.client(user) as c:
        link_resp = await c.post(
            f"/api/v1/requirements/{req.id}/links",
            json={"testCaseId": case.id},
            headers={"X-Workspace-Id": ws.id},
        )
        assert link_resp.status_code == 201
        get_resp = await c.get(
            f"/api/v1/requirements/{req.id}",
            headers={"X-Workspace-Id": ws.id},
        )
    assert get_resp.status_code == 200
    assert get_resp.json()["case_public_ids"] == ["TC-GL1"]


@pytest.mark.asyncio
async def test_delete_link_removes_join_row(api_db: ApiDb) -> None:
    """删除链接 → 204 + 联接行消失；重新删除 → 404。"""
    user = await api_db.seed_user(email="req-dlink@example.com")
    ws = await api_db.member_workspace(user, slug="req-dlink-ws")
    proj = await _project(api_db, ws.id)
    case = await _suite_and_case(api_db, proj, case_public_id="TC-DL1")
    req = Requirement(project_id=proj.id, public_id="REQ-DL1", title="x")
    await api_db.add_all([req])

    async with api_db.client(user) as c:
        await c.post(
            f"/api/v1/requirements/{req.id}/links",
            json={"testCaseId": case.id},
            headers={"X-Workspace-Id": ws.id},
        )
        first = await c.delete(
            f"/api/v1/requirements/{req.id}/links/{case.id}",
            headers={"X-Workspace-Id": ws.id},
        )
        assert first.status_code == 204
        second = await c.delete(
            f"/api/v1/requirements/{req.id}/links/{case.id}",
            headers={"X-Workspace-Id": ws.id},
        )
        assert second.status_code == 404


@pytest.mark.asyncio
async def test_link_writes_audit_rows(api_db: ApiDb) -> None:
    """创建 + 删除链接各自写入显式的 ``requirement.link_*`` 审计行。"""
    user = await api_db.seed_user(email="req-linkaudit@example.com")
    ws = await api_db.member_workspace(user, slug="req-linkaudit-ws")
    proj = await _project(api_db, ws.id)
    case = await _suite_and_case(api_db, proj, case_public_id="TC-LA1")
    req = Requirement(project_id=proj.id, public_id="REQ-LA1", title="x")
    await api_db.add_all([req])

    async with api_db.client(user) as c:
        await c.post(
            f"/api/v1/requirements/{req.id}/links",
            json={"testCaseId": case.id},
            headers={"X-Workspace-Id": ws.id},
        )
        await c.delete(
            f"/api/v1/requirements/{req.id}/links/{case.id}",
            headers={"X-Workspace-Id": ws.id},
        )
    async with api_db.maker() as session:
        rows = (await session.scalars(select(AuditLog).where(AuditLog.workspace_id == ws.id))).all()
    actions = {r.action for r in rows}
    assert "requirement.link_created" in actions
    assert "requirement.link_deleted" in actions
