"""测试 ``GET /api/v1/inbox``。

``WORKSPACE_INVITE`` (M1e-9) 是第一个真正的类型：待处理的邀请针对调用者。``DEPLOY_GATE_FAIL``、``MANUAL_RUN_FAIL``、
``MCP_HEALTH`` 和 ``FLAKY_PROMOTION`` (M1e-9 后续) 现在也是真正的类型，仅限于调用者的 ``X-Workspace-Id``，当它解析为实际的成员身份时。``AGENT_GENERATION``/``AGENT_DIAGNOSIS`` 仍然是一个线缆形状的占位符。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_db.models.case import TestCase
from divine_db.models.invitation import Invitation
from divine_db.models.mcp_provider import McpProvider
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run, RunStep
from divine_shared.domain.enums import (
    CaseSource,
    McpTransport,
    Role,
    RunStatus,
    RunTrigger,
    StepOutcome,
)

if TYPE_CHECKING:
    from api_harness import ApiDb


@pytest.mark.asyncio
async def test_inbox_returns_empty_envelope_with_no_pending_invites(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="inbox@example.com")
    ws = await api_db.member_workspace(user, slug="inbox-ws")
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/inbox", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["unreadCount"] == 0


@pytest.mark.asyncio
async def test_inbox_does_not_require_workspace_membership(api_db: ApiDb) -> None:
    """待处理的邀请针对调用者的电子邮件，而不是针对他们已属于的工作区——该端点只需要一个会话。"""
    user = await api_db.seed_user(email="inbox-403@example.com")
    other = await api_db.seed_workspace(slug="inbox-403-other", name="Other")
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/inbox", headers={"X-Workspace-Id": other.id})
    assert resp.status_code == 200
    assert resp.json()["items"] == []


@pytest.mark.asyncio
async def test_inbox_lists_pending_workspace_invite(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    alice = await api_db.seed_user(email="alice@example.com", name="Alice")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    async with api_db.client(admin) as admin_client:
        created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "alice@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]

    async with api_db.client(alice) as alice_client:
        resp = await alice_client.get("/api/v1/inbox")
        assert resp.status_code == 200
        body = resp.json()
        assert body["unreadCount"] == 1
        assert len(body["items"]) == 1
        item = body["items"][0]
        assert item["id"] == invitation_id
        assert item["kind"] == "WORKSPACE_INVITE"
        assert item["title"] == "Admin invited you to Acme"

        approved = await alice_client.post(f"/api/v1/invitations/{invitation_id}/approve")
        assert approved.status_code == 204

        after = await alice_client.get("/api/v1/inbox")
        assert after.json()["items"] == []


@pytest.mark.asyncio
async def test_inbox_invite_card_includes_expiry(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="exp-admin@example.com", name="Admin")
    alice = await api_db.seed_user(email="exp-alice@example.com", name="Alice")
    ws = await api_db.seed_workspace(slug="exp-ws", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    async with api_db.client(admin) as admin_client:
        created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "exp-alice@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]

    async with api_db.client(alice) as alice_client:
        resp = await alice_client.get("/api/v1/inbox")
    item = resp.json()["items"][0]

    async with api_db.maker() as session:
        row = await session.get(Invitation, invitation_id)
        assert row is not None
        assert item["expiresAt"] == row.expires_at.isoformat()


@pytest.mark.asyncio
async def test_inbox_lists_deploy_gate_and_manual_run_failures(api_db: ApiDb) -> None:
    """CI 触发的 FAIL/ERROR 执行表现为 ``DEPLOY_GATE_FAIL``；手动触发表现为 ``MANUAL_RUN_FAIL``。一个成功的执行和一个在调用者不属于的工作区中的失败执行绝不能出现。"""
    user = await api_db.seed_user(email="agg-runs@example.com")
    ws = await api_db.member_workspace(user, slug="agg-runs-ws")
    proj = Project(workspace_id=ws.id, slug="agg-runs-proj", name="Agg")
    await api_db.add_all([proj])

    gate_fail = Run(
        public_id="R-GATE1",
        project_id=proj.id,
        name="ci build",
        trigger=RunTrigger.CI_PUSH,
        status=RunStatus.FAIL,
    )
    manual_fail = Run(
        public_id="R-MANUAL1",
        project_id=proj.id,
        name="smoke run",
        trigger=RunTrigger.MANUAL,
        status=RunStatus.ERROR,
    )
    manual_pass = Run(
        public_id="R-PASS1",
        project_id=proj.id,
        name="passing run",
        trigger=RunTrigger.MANUAL,
        status=RunStatus.PASS,
    )
    await api_db.add_all([gate_fail, manual_fail, manual_pass])

    other_ws = await api_db.seed_workspace(slug="agg-other-ws", name="Other")
    other_proj = Project(workspace_id=other_ws.id, slug="agg-other-proj", name="Other")
    await api_db.add_all([other_proj])
    other_fail = Run(
        public_id="R-OTHER1",
        project_id=other_proj.id,
        name="other fail",
        trigger=RunTrigger.CI_PUSH,
        status=RunStatus.FAIL,
    )
    await api_db.add_all([other_fail])

    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/inbox", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    refs = {(item["kind"], item["ref"]) for item in resp.json()["items"]}
    assert ("DEPLOY_GATE_FAIL", "R-GATE1") in refs
    assert ("MANUAL_RUN_FAIL", "R-MANUAL1") in refs
    assert not any(ref == "R-PASS1" for _, ref in refs)
    assert not any(ref == "R-OTHER1" for _, ref in refs)


@pytest.mark.asyncio
async def test_inbox_lists_unhealthy_mcp_provider_only(api_db: ApiDb) -> None:
    """一个 ``down`` 工作区提供商会显示；一个健康的提供者和一个捆绑的（全局，``workspace_id`` 为空）提供者不会显示。"""
    user = await api_db.seed_user(email="agg-mcp@example.com")
    ws = await api_db.member_workspace(user, slug="agg-mcp-ws")

    down = McpProvider(
        workspace_id=ws.id,
        name="flaky-mcp",
        kind="custom",
        endpoint="http://example.test",
        transport=McpTransport.STDIO,
        health_status="down",
    )
    healthy = McpProvider(
        workspace_id=ws.id,
        name="ok-mcp",
        kind="custom",
        endpoint="http://example.test",
        transport=McpTransport.STDIO,
        health_status="ok",
    )
    bundled_down = McpProvider(
        workspace_id=None,
        name="bundled-mcp",
        kind="custom",
        endpoint="http://example.test",
        transport=McpTransport.STDIO,
        health_status="down",
    )
    await api_db.add_all([down, healthy, bundled_down])

    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/inbox", headers={"X-Workspace-Id": ws.id})
    mcp_items = [item for item in resp.json()["items"] if item["kind"] == "MCP_HEALTH"]
    assert len(mcp_items) == 1
    assert mcp_items[0]["ref"] == "flaky-mcp"


@pytest.mark.asyncio
async def test_inbox_lists_flaky_promotion_card(api_db: ApiDb) -> None:
    """重用现有的 M1-26 随机规则（变异 > 0.2，>= 3 个样本）。"""
    user = await api_db.seed_user(email="agg-flaky@example.com")
    ws = await api_db.member_workspace(user, slug="agg-flaky-ws")
    proj = Project(workspace_id=ws.id, slug="agg-flaky-proj", name="Flaky")
    await api_db.add_all([proj])
    suite = Suite(project_id=proj.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(
        suite_id=suite.id, public_id="TC-INBOXFLAKE", name="flaky", source=CaseSource.MANUAL
    )
    await api_db.add_all([case])
    outcomes = [
        StepOutcome.PASS,
        StepOutcome.FAIL,
        StepOutcome.PASS,
        StepOutcome.FAIL,
        StepOutcome.PASS,
    ]
    for i, outcome in enumerate(outcomes):
        run = Run(
            public_id=f"R-IBFL{i}",
            project_id=proj.id,
            name="run",
            trigger=RunTrigger.MANUAL,
            status=RunStatus.PASS,
        )
        await api_db.add_all([run])
        await api_db.add_all(
            [RunStep(run_id=run.id, case_id=case.id, step_order=1, outcome=outcome)]
        )

    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/inbox", headers={"X-Workspace-Id": ws.id})
    flaky_items = [item for item in resp.json()["items"] if item["kind"] == "FLAKY_PROMOTION"]
    assert len(flaky_items) == 1
    assert flaky_items[0]["ref"] == "TC-INBOXFLAKE"


@pytest.mark.asyncio
async def test_inbox_omits_workspace_scoped_cards_for_non_member_workspace(api_db: ApiDb) -> None:
    """一个调用者为一个他们不属于的工作区发送 ``X-Workspace-Id``，必须看不到该工作区的运行状态/健康状况/可疑缺陷卡片——该标头仅在进行实际成员身份检查后才会被解析（参见 ``_member_workspace_id``）。"""
    user = await api_db.seed_user(email="agg-nonmember@example.com")
    foreign_ws = await api_db.seed_workspace(slug="agg-nonmember-ws", name="Foreign")
    proj = Project(workspace_id=foreign_ws.id, slug="agg-foreign-proj", name="Foreign")
    await api_db.add_all([proj])
    fail_run = Run(
        public_id="R-FOREIGN1",
        project_id=proj.id,
        name="fail",
        trigger=RunTrigger.CI_PUSH,
        status=RunStatus.FAIL,
    )
    await api_db.add_all([fail_run])

    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/inbox", headers={"X-Workspace-Id": foreign_ws.id})
    assert resp.status_code == 200
    assert resp.json()["items"] == []
