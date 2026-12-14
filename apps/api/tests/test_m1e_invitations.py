"""M1e 邀请端点测试。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from api_harness import ApiDb
from fastapi_users.password import PasswordHelper
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from divine_api.auth.db import get_async_session
from divine_api.auth.manager import current_active_user
from divine_api.main import create_app
from divine_db.models.audit import AuditLog
from divine_db.models.invitation import Invitation
from divine_db.models.tenancy import Membership
from divine_db.models.user import User
from divine_shared.domain.enums import Role


async def _client_for(api_db: ApiDb, user: User | None) -> AsyncClient:
    app = create_app()

    async def _override_session() -> AsyncIterator[object]:
        async with api_db.maker() as session:
            yield session

    async def _override_current_user() -> User:
        assert user is not None
        async with api_db.maker() as session:
            db_user = await session.get(User, user.id)
            assert db_user is not None
            return db_user

    app.dependency_overrides[get_async_session] = _override_session
    if user is not None:
        app.dependency_overrides[current_active_user] = _override_current_user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_admin_can_create_validate_resend_revoke_invitation(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    client = await _client_for(api_db, admin)
    async with client:
        created = await client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "qa@example.com", "role": "QA"},
        )
        assert created.status_code == 201
        payload = created.json()
        assert payload["link"].startswith("http://localhost:3000/accept-invite?token=")
        token = payload["link"].split("token=", 1)[1]

        validated = await client.get(f"/api/v1/invitations/validate?token={token}")
        assert validated.status_code == 200
        assert validated.json()["email"] == "qa@example.com"

        resent = await client.post(f"/api/v1/invitations/{payload['id']}/resend")
        assert resent.status_code == 200
        new_token = resent.json()["link"].split("token=", 1)[1]
        assert new_token != token

        revoked = await client.post(f"/api/v1/invitations/{payload['id']}/revoke")
        assert revoked.status_code == 204

        invalid = await client.get(f"/api/v1/invitations/validate?token={new_token}")
        assert invalid.status_code == 404


@pytest.mark.asyncio
async def test_viewer_cannot_create_invitation(api_db: ApiDb) -> None:
    viewer = await api_db.seed_user(email="viewer@example.com", name="Viewer")
    ws = await api_db.member_workspace(viewer, slug="acme", name="Acme")
    client = await _client_for(api_db, viewer)
    async with client:
        response = await client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "qa@example.com", "role": "QA"},
        )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_accept_invite_creates_user_membership_and_session(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)
    authed = await _client_for(api_db, admin)
    async with authed:
        created = await authed.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "qa@example.com", "role": "QA"},
        )
    token = created.json()["link"].split("token=", 1)[1]

    public = await _client_for(api_db, None)
    async with public:
        accepted = await public.post(
            "/api/v1/auth/accept-invite",
            json={
                "token": token,
                "email": "qa@example.com",
                "name": "QA User",
                "password": "secret123",
            },
        )

    assert accepted.status_code == 200
    assert "set-cookie" in accepted.headers
    async with api_db.maker() as session:
        user = await session.scalar(select(User).filter_by(email="qa@example.com"))
        assert user is not None
        assert user.name == "QA User"
        assert PasswordHelper().verify_and_update("secret123", user.hashed_password)[0]
        membership = await session.scalar(
            select(Membership).where(
                Membership.workspace_id == ws.id, Membership.user_id == user.id
            )
        )
        assert membership is not None
        assert membership.role == Role.QA


@pytest.mark.asyncio
async def test_invite_rejects_existing_workspace_member(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    existing = await api_db.seed_user(email="qa@example.com", name="QA")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)
    await api_db.seed_membership(workspace_id=ws.id, user_id=existing.id, role=Role.QA)

    client = await _client_for(api_db, admin)
    async with client:
        response = await client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "qa@example.com", "role": "QA"},
        )

    assert response.status_code == 409


@pytest.mark.asyncio
async def test_accept_invite_requires_matching_email(api_db: ApiDb) -> None:
    """转发的链接不能让 B 作为 A 注册：邮箱必须匹配。"""
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)
    authed = await _client_for(api_db, admin)
    async with authed:
        created = await authed.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "alice@example.com", "role": "QA"},
        )
    token = created.json()["link"].split("token=", 1)[1]

    public = await _client_for(api_db, None)
    async with public:
        response = await public.post(
            "/api/v1/auth/accept-invite",
            json={
                "token": token,
                "email": "bob@example.com",
                "name": "Bob",
                "password": "secret123",
            },
        )

    assert response.status_code == 403
    async with api_db.maker() as session:
        assert await session.scalar(select(User).filter_by(email="bob@example.com")) is None


@pytest.mark.asyncio
async def test_accept_invite_existing_active_account_requires_login(api_db: ApiDb) -> None:
    """活跃账户已绑定，不会被接管：不会重置，不会创建会话。"""
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    existing = await api_db.seed_user(email="alice@example.com", name="Alice")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)
    original_hash = existing.hashed_password
    authed = await _client_for(api_db, admin)
    async with authed:
        created = await authed.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "alice@example.com", "role": "QA"},
        )
    token = created.json()["link"].split("token=", 1)[1]

    public = await _client_for(api_db, None)
    async with public:
        response = await public.post(
            "/api/v1/auth/accept-invite",
            json={
                "token": token,
                "email": "alice@example.com",
                "name": "Alice Hijacker",
                "password": "attacker-pass",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["requires_login"] is True
    assert "set-cookie" not in response.headers
    async with api_db.maker() as session:
        user = await session.get(User, existing.id)
        assert user is not None
        # 接受邀请不会更改密码和名称。
        assert user.hashed_password == original_hash
        assert user.name == "Alice"
        assert user.is_active
        membership = await session.scalar(
            select(Membership).where(
                Membership.workspace_id == ws.id, Membership.user_id == user.id
            )
        )
        assert membership is not None
        assert membership.role == Role.QA


@pytest.mark.asyncio
async def test_lookup_invitee_reports_existing_and_unknown_email(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    await api_db.seed_user(email="alice@example.com", name="Alice")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    client = await _client_for(api_db, admin)
    async with client:
        known = await client.get(
            f"/api/v1/workspaces/{ws.id}/invitations/lookup?email=alice@example.com"
        )
        assert known.status_code == 200
        assert known.json() == {"exists": True, "name": "Alice"}

        unknown = await client.get(
            f"/api/v1/workspaces/{ws.id}/invitations/lookup?email=nobody@example.com"
        )
        assert unknown.status_code == 200
        assert unknown.json() == {"exists": False, "name": None}


@pytest.mark.asyncio
async def test_lookup_invitee_forbidden_for_non_manager(api_db: ApiDb) -> None:
    viewer = await api_db.seed_user(email="viewer@example.com", name="Viewer")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=viewer.id, role=Role.VIEWER)

    client = await _client_for(api_db, viewer)
    async with client:
        response = await client.get(
            f"/api/v1/workspaces/{ws.id}/invitations/lookup?email=anyone@example.com"
        )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_approve_invitation_grants_membership_without_password(api_db: ApiDb) -> None:
    """已注册邀请者的应用内路径：无需令牌，无需密码，无需绕道设置名称 —— 只需经过认证的批准。"""
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    alice = await api_db.seed_user(email="alice@example.com", name="Alice")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    admin_client = await _client_for(api_db, admin)
    async with admin_client:
        created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "alice@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]

    alice_client = await _client_for(api_db, alice)
    async with alice_client:
        inbox = await alice_client.get("/api/v1/inbox")
        assert inbox.status_code == 200
        items = inbox.json()["items"]
        assert len(items) == 1
        assert items[0]["id"] == invitation_id
        assert items[0]["kind"] == "WORKSPACE_INVITE"
        assert "Acme" in items[0]["title"]

        approved = await alice_client.post(f"/api/v1/invitations/{invitation_id}/approve")
        assert approved.status_code == 204

        # 已解决的邀请会从收件箱中移除。
        inbox_after = await alice_client.get("/api/v1/inbox")
        assert inbox_after.json()["items"] == []

    async with api_db.maker() as session:
        membership = await session.scalar(
            select(Membership).where(
                Membership.workspace_id == ws.id, Membership.user_id == alice.id
            )
        )
        assert membership is not None
        assert membership.role == Role.QA

        audit_row = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "invitation.approve",
                AuditLog.resource_id == invitation_id,
            )
        )
        assert audit_row is not None
        assert audit_row.workspace_id == ws.id
        assert audit_row.user_id == alice.id


@pytest.mark.asyncio
async def test_approve_invitation_rejects_mismatched_email(api_db: ApiDb) -> None:
    """M1e 邮箱绑定不变式也保护应用内批准路径：只有被邀请的地址可以声称邀请，永远不会是当前登录的任何人。"""
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    await api_db.seed_user(email="alice@example.com", name="Alice")
    bob = await api_db.seed_user(email="bob@example.com", name="Bob")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    admin_client = await _client_for(api_db, admin)
    async with admin_client:
        created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "alice@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]

    bob_client = await _client_for(api_db, bob)
    async with bob_client:
        response = await bob_client.post(f"/api/v1/invitations/{invitation_id}/approve")
    assert response.status_code == 403

    async with api_db.maker() as session:
        membership = await session.scalar(
            select(Membership).where(Membership.workspace_id == ws.id, Membership.user_id == bob.id)
        )
        assert membership is None


@pytest.mark.asyncio
async def test_decline_invitation_marks_declined_and_hides_from_inbox(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    alice = await api_db.seed_user(email="alice@example.com", name="Alice")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    admin_client = await _client_for(api_db, admin)
    async with admin_client:
        created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "alice@example.com", "role": "VIEWER"},
        )
        invitation_id = created.json()["id"]

    alice_client = await _client_for(api_db, alice)
    async with alice_client:
        declined = await alice_client.post(f"/api/v1/invitations/{invitation_id}/decline")
        assert declined.status_code == 204

        inbox_after = await alice_client.get("/api/v1/inbox")
        assert inbox_after.json()["items"] == []

        # 拒绝两次会返回404错误，而不是默默忽略：状态是最终状态。
        again = await alice_client.post(f"/api/v1/invitations/{invitation_id}/decline")
        assert again.status_code == 404

    # 管理员必须能够看到拒绝记录——它不是“仍然待处理”。
    admin_client_2 = await _client_for(api_db, admin)
    async with admin_client_2:
        listing = await admin_client_2.get(f"/api/v1/workspaces/{ws.id}/invitations")
        row = next(item for item in listing.json()["items"] if item["id"] == invitation_id)
        assert row["declined_at"] is not None
        assert row["accepted_at"] is None
        assert row["revoked_at"] is None

    async with api_db.maker() as session:
        membership = await session.scalar(
            select(Membership).where(
                Membership.workspace_id == ws.id, Membership.user_id == alice.id
            )
        )
        assert membership is None

        audit_row = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "invitation.decline",
                AuditLog.resource_id == invitation_id,
            )
        )
        assert audit_row is not None
        assert audit_row.user_id == alice.id


@pytest.mark.asyncio
async def test_declined_invitation_cannot_be_accepted_via_stale_email_link(
    api_db: ApiDb,
) -> None:
    """在收件箱中拒绝邀请必须同时使原始邮件链接失效——否则，在受邀人拒绝后，转发或缓存的链接仍然会授予访问权限."""
    admin = await api_db.seed_user(email="admin@example.com", name="Admin")
    ws = await api_db.seed_workspace(slug="acme", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    admin_client = await _client_for(api_db, admin)
    async with admin_client:
        created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "carol@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]
        token = created.json()["link"].split("token=", 1)[1]

    # 卡罗尔注册，应用内拒绝邀请，然后原始的电子邮件链接——她（或截获它的人）仍然可能持有——也必须失效。
    # 她（或拦截到这条信息的人）可能也已经死了。
    carol = await api_db.seed_user(email="carol@example.com", name="Carol")
    carol_client = await _client_for(api_db, carol)
    async with carol_client:
        declined = await carol_client.post(f"/api/v1/invitations/{invitation_id}/decline")
        assert declined.status_code == 204

    public_client = await _client_for(api_db, None)
    async with public_client:
        validated = await public_client.get(f"/api/v1/invitations/validate?token={token}")
        assert validated.status_code == 404

        accepted = await public_client.post(
            "/api/v1/auth/accept-invite",
            json={
                "token": token,
                "email": "carol@example.com",
                "name": "Carol",
                "password": "whatever123",
            },
        )
        assert accepted.status_code == 404

    async with api_db.maker() as session:
        membership = await session.scalar(
            select(Membership).where(
                Membership.workspace_id == ws.id, Membership.user_id == carol.id
            )
        )
        assert membership is None


@pytest.mark.asyncio
async def test_create_invitation_writes_audit_row(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="audit-create-admin@example.com", name="Admin")
    ws = await api_db.seed_workspace(slug="audit-create-ws", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    client = await _client_for(api_db, admin)
    async with client:
        created = await client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "qa@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]

    async with api_db.maker() as session:
        audit_row = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "invitation.create",
                AuditLog.resource_id == invitation_id,
            )
        )
        assert audit_row is not None
        assert audit_row.workspace_id == ws.id
        assert audit_row.user_id == admin.id
        assert audit_row.metadata_json is not None
        assert audit_row.metadata_json["email"] == "qa@example.com"


@pytest.mark.asyncio
async def test_revoke_and_resend_invitation_write_audit_rows(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="audit-rr-admin@example.com", name="Admin")
    ws = await api_db.seed_workspace(slug="audit-rr-ws", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    client = await _client_for(api_db, admin)
    async with client:
        created = await client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "qa@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]

        resent = await client.post(f"/api/v1/invitations/{invitation_id}/resend")
        assert resent.status_code == 200

        revoked = await client.post(f"/api/v1/invitations/{invitation_id}/revoke")
        assert revoked.status_code == 204

    async with api_db.maker() as session:
        resend_row = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "invitation.resend",
                AuditLog.resource_id == invitation_id,
            )
        )
        assert resend_row is not None
        assert resend_row.user_id == admin.id

        revoke_row = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "invitation.revoke",
                AuditLog.resource_id == invitation_id,
            )
        )
        assert revoke_row is not None
        assert revoke_row.user_id == admin.id


@pytest.mark.asyncio
async def test_accept_invite_writes_audit_row(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="audit-accept-admin@example.com", name="Admin")
    ws = await api_db.seed_workspace(slug="audit-accept-ws", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)
    authed = await _client_for(api_db, admin)
    async with authed:
        created = await authed.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "qa-accept@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]
    token = created.json()["link"].split("token=", 1)[1]

    public = await _client_for(api_db, None)
    async with public:
        accepted = await public.post(
            "/api/v1/auth/accept-invite",
            json={
                "token": token,
                "email": "qa-accept@example.com",
                "name": "QA User",
                "password": "secret123",
            },
        )
        assert accepted.status_code == 200

    async with api_db.maker() as session:
        user = await session.scalar(select(User).filter_by(email="qa-accept@example.com"))
        assert user is not None
        audit_row = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "invitation.accept",
                AuditLog.resource_id == invitation_id,
            )
        )
        assert audit_row is not None
        assert audit_row.workspace_id == ws.id
        assert audit_row.user_id == user.id


# ---------------------------------------------------------------------------
# WS 广播 — 邀请.resolved (M1e-9 追踪)
# ---------------------------------------------------------------------------


# mypy: warn_unused_ignores=False
async def _drain_one(pubsub: object, received: list[bytes]) -> None:
    await pubsub.get_message(ignore_subscribe_messages=False, timeout=1.0)  # type: ignore[attr-defined]
    for _ in range(5):
        msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)  # type: ignore[attr-defined]
        if msg is not None:
            received.append(msg["data"])
            return


@pytest.mark.asyncio
async def test_approve_invitation_emits_ws_event(api_db: ApiDb) -> None:
    """批准会发布 `invitation.resolved`，以便邀请管理员的成员面板可以实时刷新，而不是手动刷新。"""
    import fakeredis
    import fakeredis.aioredis
    from asgi_lifespan import LifespanManager

    admin = await api_db.seed_user(email="ws-approve-admin@example.com", name="Admin")
    alice = await api_db.seed_user(email="ws-approve-alice@example.com", name="Alice")
    ws = await api_db.seed_workspace(slug="ws-approve-ws", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    admin_client = await _client_for(api_db, admin)
    async with admin_client:
        created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "ws-approve-alice@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]

    server = fakeredis.FakeServer()
    redis_client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    received: list[bytes] = []

    app = api_db.app_for(alice)
    app.state.ws_redis = redis_client
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(f"workspace:{ws.id}")

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            approved = await c.post(f"/api/v1/invitations/{invitation_id}/approve")
            assert approved.status_code == 204
            await _drain_one(pubsub, received)

    await pubsub.aclose()  # type: ignore[no-untyped-call]
    await redis_client.aclose()  # type: ignore[no-untyped-call]
    assert received, "WS publish must reach the workspace:<id> channel"
    decoded = received[0].decode()
    assert "invitation.resolved" in decoded
    assert "approved" in decoded


@pytest.mark.asyncio
async def test_decline_invitation_emits_ws_event(api_db: ApiDb) -> None:
    import fakeredis
    import fakeredis.aioredis
    from asgi_lifespan import LifespanManager

    admin = await api_db.seed_user(email="ws-decline-admin@example.com", name="Admin")
    alice = await api_db.seed_user(email="ws-decline-alice@example.com", name="Alice")
    ws = await api_db.seed_workspace(slug="ws-decline-ws", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    admin_client = await _client_for(api_db, admin)
    async with admin_client:
        created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "ws-decline-alice@example.com", "role": "QA"},
        )
        invitation_id = created.json()["id"]

    server = fakeredis.FakeServer()
    redis_client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    received: list[bytes] = []

    app = api_db.app_for(alice)
    app.state.ws_redis = redis_client
    pubsub = redis_client.pubsub()
    await pubsub.subscribe(f"workspace:{ws.id}")

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            declined = await c.post(f"/api/v1/invitations/{invitation_id}/decline")
            assert declined.status_code == 204
            await _drain_one(pubsub, received)

    await pubsub.aclose()  # type: ignore[no-untyped-call]
    await redis_client.aclose()  # type: ignore[no-untyped-call]
    assert received, "WS publish must reach the workspace:<id> channel"
    decoded = received[0].decode()
    assert "invitation.resolved" in decoded
    assert "declined" in decoded


@pytest.mark.asyncio
async def test_update_invitation_role_success_and_audit_log(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="patch-admin@example.com", name="Admin")
    ws = await api_db.seed_workspace(slug="patch-ws", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    client = await _client_for(api_db, admin)
    async with client:
        created = await client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "patch-target@example.com", "role": "QA"},
        )
        assert created.status_code == 201
        invitation_id = created.json()["id"]

        updated = await client.patch(
            f"/api/v1/invitations/{invitation_id}",
            json={"role": "VIEWER"},
        )
        assert updated.status_code == 200
        assert updated.json()["role"] == "VIEWER"

    async with api_db.maker() as session:
        inv = await session.get(Invitation, invitation_id)
        assert inv is not None
        assert inv.role == Role.VIEWER

        audit_row = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "invitation.update_role",
                AuditLog.resource_id == invitation_id,
            )
        )
        assert audit_row is not None
        assert audit_row.user_id == admin.id
        assert audit_row.workspace_id == ws.id
        assert audit_row.metadata_json == {"role": "VIEWER", "email": "patch-target@example.com"}


@pytest.mark.asyncio
async def test_update_invitation_role_rejects_non_pending(api_db: ApiDb) -> None:
    admin = await api_db.seed_user(email="patch-guard-admin@example.com", name="Admin")
    target = await api_db.seed_user(email="patch-guard-target@example.com", name="Target")
    ws = await api_db.seed_workspace(slug="patch-guard-ws", name="Acme")
    await api_db.seed_membership(workspace_id=ws.id, user_id=admin.id, role=Role.ADMIN)

    admin_client = await _client_for(api_db, admin)
    target_client = await _client_for(api_db, target)

    async with admin_client:
        # 用例 1: 撤销邀请
        rev_created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "revoked@example.com", "role": "QA"},
        )
        rev_id = rev_created.json()["id"]
        revoked = await admin_client.post(f"/api/v1/invitations/{rev_id}/revoke")
        assert revoked.status_code == 204

        patch_rev = await admin_client.patch(
            f"/api/v1/invitations/{rev_id}",
            json={"role": "VIEWER"},
        )
        assert patch_rev.status_code == 409
        assert "no longer pending" in patch_rev.json()["detail"].lower()

        # Case 2: 已拒邀请
        dec_created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "patch-guard-target@example.com", "role": "QA"},
        )
        dec_id = dec_created.json()["id"]

        async with target_client:
            declined = await target_client.post(f"/api/v1/invitations/{dec_id}/decline")
            assert declined.status_code == 204

        patch_dec = await admin_client.patch(
            f"/api/v1/invitations/{dec_id}",
            json={"role": "VIEWER"},
        )
        assert patch_dec.status_code == 409
        assert "no longer pending" in patch_dec.json()["detail"].lower()

        # 用例 3: 过期的邀请
        exp_created = await admin_client.post(
            f"/api/v1/workspaces/{ws.id}/invitations",
            json={"email": "expired@example.com", "role": "QA"},
        )
        exp_id = exp_created.json()["id"]

        async with api_db.maker() as session:
            exp_inv = await session.get(Invitation, exp_id)
            assert exp_inv is not None
            exp_inv.expires_at = datetime.now(tz=UTC) - timedelta(hours=1)
            await session.commit()

        patch_exp = await admin_client.patch(
            f"/api/v1/invitations/{exp_id}",
            json={"role": "VIEWER"},
        )
        assert patch_exp.status_code == 409
        assert "no longer pending" in patch_exp.json()["detail"].lower()
