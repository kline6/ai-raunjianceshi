"""``POST /api/v1/webhooks/jira`` 的测试（M1d-18）。

覆盖了计划-05b §M1d-18 中列出的矩阵，以及实现者任务简报中指出的额外情况（幂等性、终端状态 ``resolved_at`` 切换、跨工作区隔离、审计 + 工作区产物发射）。
布线遵循 ``test_test_cases_writes`` 中的模式，用于 WS 总线（``fakeredis`` 在 ``app.state.ws_redis`` 上 + 显式的 pubsub 订阅者），并用一个单独的 ``fakeredis`` 代替 ``get_dedup_redis``，因此 SETNX 去重永远不会打开一个真实的代理。
"""

# mypy: warn_unused_ignores=False
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import fakeredis
import fakeredis.aioredis
import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from divine_api.deps.dedup_redis import get_dedup_redis
from divine_db.models.audit import AuditLog
from divine_db.models.defect import Defect, ExternalIssue
from divine_db.models.integration import Integration
from divine_db.public_id import set_workspace_id
from divine_shared.domain.enums import (
    DefectStatus,
    DiagnosisKind,
    IntegrationKind,
    Severity,
)

if TYPE_CHECKING:
    from api_harness import ApiDb


_VALID_SECRET = "jira-hook-secret-fixture"
_WRONG_SECRET = "jira-hook-wrong-fixture"

_JIRA_SECRETS_BLOB = json.dumps(
    {
        "url": "https://acme.atlassian.net",
        "email": "ops@acme.test",
        "token": "tok-fixture",
        "auth_type": "cloud_api_token",
        "deployment": "cloud",
    }
)


# ---------------------------------------------------------------------------
# 播种辅助工具
# ---------------------------------------------------------------------------


@dataclass
class _Seeded:
    workspace_id: str
    integration: Integration
    defect: Defect
    external: ExternalIssue


async def _seed(
    api_db: ApiDb,
    *,
    slug: str,
    issue_key: str = "PROJ-42",
    initial_status: DefectStatus = DefectStatus.OPEN,
    secret: str = _VALID_SECRET,
    integration_kind: IntegrationKind = IntegrationKind.JIRA,
    resolved_at: datetime | None = None,
    with_external_link: bool = True,
) -> _Seeded:
    """工作区 + Jira 集成（URL 密钥 + 调用器凭据）+ 缺陷（可选外部问题链接）。"""
    user = await api_db.seed_user(email=f"{slug}@example.com")
    ws = await api_db.member_workspace(user, slug=slug)
    integration = Integration(
        workspace_id=ws.id,
        kind=integration_kind,
        name="acme jira",
        config={
            "project_key": "PROJ",
            "webhook_secret": secret,
        },
        secrets_encrypted=_JIRA_SECRETS_BLOB,
        status="active",
    )
    await api_db.add_all([integration])
    defect = Defect(
        workspace_id=ws.id,
        title="login flakes",
        severity=Severity.HIGH,
        status=initial_status,
        created_by="auto-filer@divine",
        agent_diagnosis_kind=DiagnosisKind.MANUAL_TRIAGE,
        resolved_at=resolved_at,
    )
    # ``Defect`` 使用的工作区公共编号序列 —— 附加
    # 暂存的工作区上下文，``before_insert`` 监听器消耗的上下文。
    # `SUIT-<n>` 的值在刷新时被分配。
    set_workspace_id(defect, ws.id)
    await api_db.add_all([defect])
    external = ExternalIssue(
        defect_id=defect.id,
        provider="jira",
        external_id=issue_key,
        external_url=f"https://acme.atlassian.net/browse/{issue_key}",
    )
    if with_external_link:
        await api_db.add_all([external])
    return _Seeded(
        workspace_id=ws.id,
        integration=integration,
        defect=defect,
        external=external,
    )


def _issue_updated_payload(
    *,
    issue_key: str = "PROJ-42",
    status_name: str = "In Progress",
    changelog_id: str = "10001",
    from_status: str = "To Do",
) -> dict[str, Any]:
    """最小但具代表性的 Jira ``issue_updated`` 载体。"""
    return {
        "webhookEvent": "jira:issue_updated",
        "issue": {
            "id": "10009",
            "key": issue_key,
            "fields": {
                "status": {"name": status_name},
            },
        },
        "changelog": {
            "id": changelog_id,
            "items": [
                {
                    "field": "status",
                    "fromString": from_status,
                    "toString": status_name,
                }
            ],
        },
    }


def _build_app(api_db: ApiDb, *, redis: Any, ws_redis: Any = None) -> Any:
    """使用 dedup-redis 覆盖 + 可选的 ws redis 注入构建应用。"""
    app = api_db.app_for(None)

    async def _override_redis() -> Any:
        return redis

    app.dependency_overrides[get_dedup_redis] = _override_redis
    if ws_redis is not None:
        app.state.ws_redis = ws_redis
    return app


async def _fetch_audit(api_db: ApiDb, defect_id: str, action: str) -> AuditLog | None:
    async with api_db.maker() as session:
        stmt = (
            select(AuditLog)
            .where(AuditLog.resource_id == defect_id, AuditLog.action == action)
            .order_by(AuditLog.created_at.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


async def _fetch_defect(api_db: ApiDb, defect_id: str) -> Defect | None:
    async with api_db.maker() as session:
        return await session.get(Defect, defect_id)


# ---------------------------------------------------------------------------
# 成功路径
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_jira_issue_updated_event_finds_local_defect_by_external_id_and_updates_status(
    api_db: ApiDb,
) -> None:
    """有效的密钥 + 映射的状态名称 → 202 + 缺陷状态翻转。"""
    seeded = await _seed(api_db, slug="jw-happy", initial_status=DefectStatus.OPEN)

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(status_name="In Progress"),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call] 认证
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body == {
        "defectId": seeded.defect.id,
        "fromStatus": "OPEN",
        "toStatus": "IN_PROGRESS",
    }
    refreshed = await _fetch_defect(api_db, seeded.defect.id)
    assert refreshed is not None
    assert refreshed.status == DefectStatus.IN_PROGRESS


# ---------------------------------------------------------------------------
# 认证
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_jira_missing_secret_returns_401(api_db: ApiDb) -> None:
    """没有 ``?secret=`` 查询 → 401，从不触及 dedup 或数据库。"""
    await _seed(api_db, slug="jw-401-missing")

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/jira",
                json=_issue_updated_payload(),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_jira_wrong_secret_returns_401_constant_time(api_db: ApiDb) -> None:
    """错误的 ``?secret=`` → 即使工作区存在也会返回 401。"""
    await _seed(api_db, slug="jw-401-wrong")

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_WRONG_SECRET}",
                json=_issue_updated_payload(),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call] 事件过滤+负载形状
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# 未修改
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_jira_non_issue_updated_event_returns_200_ignored(api_db: ApiDb) -> None:
    """其他 ``webhookEvent`` 值（例如 ``jira:issue_created``）→ 200 忽略，不写入数据库。"""
    seeded = await _seed(api_db, slug="jw-other-event", initial_status=DefectStatus.OPEN)

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json={
                    "webhookEvent": "jira:issue_created",
                    "issue": {"key": "PROJ-42"},
                },
            )
    await dedup.aclose()  # type: ignore[no-untyped-call] 忽略[无未类型调用]
    assert resp.status_code == 200
    assert resp.json() == {"ignored": True, "reason": "unsupported_event"}
    refreshed = await _fetch_defect(api_db, seeded.defect.id)
    assert refreshed is not None
    assert refreshed.status == DefectStatus.OPEN  # 未修改


@pytest.mark.asyncio
async def test_jira_unknown_issue_key_returns_200_ignored(api_db: ApiDb) -> None:
    """与本地未关联的 ``issue_updated`` → 200 ``unknown_issue``。"""
    await _seed(api_db, slug="jw-unknown", issue_key="PROJ-42")

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(issue_key="PROJ-9999"),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 200
    assert resp.json() == {"ignored": True, "reason": "unknown_issue"}


@pytest.mark.asyncio
async def test_jira_unmappable_status_returns_200_ignored_and_audits(api_db: ApiDb) -> None:
    """StatusMap 未识别的状态名称 → 200 + 审计跳过行。"""
    seeded = await _seed(api_db, slug="jw-unmappable", initial_status=DefectStatus.OPEN)

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(status_name="Pending Review"),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 200
    assert resp.json() == {"ignored": True, "reason": "unmappable_status"}
    refreshed = await _fetch_defect(api_db, seeded.defect.id)
    assert refreshed is not None
    assert refreshed.status == DefectStatus.OPEN
    audit = await _fetch_audit(api_db, seeded.defect.id, "defect.status_sync_skipped_unmappable")
    assert audit is not None
    metadata = audit.metadata_json or {}
    assert metadata.get("external_status_name") == "Pending Review"
    assert metadata.get("integration_id") == seeded.integration.id


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_jira_no_local_change_when_status_already_matches_returns_200(
    api_db: ApiDb,
) -> None:
    """已处于映射状态的缺陷 → 200 ``no_status_change``（无审计，无工作区更新）。"""
    seeded = await _seed(api_db, slug="jw-idemp", initial_status=DefectStatus.IN_PROGRESS)

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(status_name="In Progress"),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 200
    assert resp.json() == {"ignored": True, "reason": "no_status_change"}
    audit = await _fetch_audit(api_db, seeded.defect.id, "defect.status_synced_from_jira")
    assert audit is None


@pytest.mark.asyncio
async def test_jira_dedup_via_changelog_id_replay_no_op(api_db: ApiDb) -> None:
    """TTL 窗口内相同的变更日志 ID → 第二个请求 200 ``duplicate``。"""
    seeded = await _seed(api_db, slug="jw-dedup", initial_status=DefectStatus.OPEN)

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            first = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(status_name="In Progress", changelog_id="dedup-key-1"),
            )
            # 重置缺陷以便第二次调用可以对其进行处理 ——
            # 这是严格的去重检查：重放返回 `duplicate` 即使存在需要应用的更改。
            # 当有变更需要应用时。
            async with api_db.maker() as session:
                row = await session.get(Defect, seeded.defect.id)
                assert row is not None
                row.status = DefectStatus.OPEN
                await session.commit()
            second = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(status_name="In Progress", changelog_id="dedup-key-1"),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call]
    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json() == {"ignored": True, "reason": "duplicate"}


# ---------------------------------------------------------------------------
# resolved_at 调换
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_jira_mapped_to_resolved_sets_resolved_at(api_db: ApiDb) -> None:
    """进入终端状态时会标记 ``resolved_at``。"""
    seeded = await _seed(api_db, slug="jw-resolve", initial_status=DefectStatus.IN_PROGRESS)
    assert seeded.defect.resolved_at is None

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(status_name="Resolved"),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 202
    refreshed = await _fetch_defect(api_db, seeded.defect.id)
    assert refreshed is not None
    assert refreshed.status == DefectStatus.RESOLVED
    assert refreshed.resolved_at is not None


@pytest.mark.asyncio
async def test_jira_reopen_from_closed_clears_resolved_at(api_db: ApiDb) -> None:
    """通过 Jira webhook 重新打开已关闭的缺陷会清除 ``resolved_at``。"""
    seeded = await _seed(
        api_db,
        slug="jw-reopen",
        initial_status=DefectStatus.CLOSED,
        resolved_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert seeded.defect.resolved_at is not None

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(status_name="To Do"),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 202
    refreshed = await _fetch_defect(api_db, seeded.defect.id)
    assert refreshed is not None
    assert refreshed.status == DefectStatus.OPEN
    assert refreshed.resolved_at is None


# ---------------------------------------------------------------------------
# 审核 + WS
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_jira_writes_audit_with_action_defect_status_synced_from_jira(
    api_db: ApiDb,
) -> None:
    """成功的同步会在元数据中写入标准操作和审计行。"""
    seeded = await _seed(api_db, slug="jw-audit", initial_status=DefectStatus.OPEN)

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(status_name="In Progress", changelog_id="aud-1"),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 202
    audit = await _fetch_audit(api_db, seeded.defect.id, "defect.status_synced_from_jira")
    assert audit is not None
    metadata = audit.metadata_json or {}
    assert metadata.get("from_status") == "OPEN"
    assert metadata.get("to_status") == "IN_PROGRESS"
    assert metadata.get("external_status_name") == "In Progress"
    assert metadata.get("external_id") == "PROJ-42"
    assert metadata.get("integration_id") == seeded.integration.id
    assert metadata.get("correlation_id") == "aud-1"


@pytest.mark.asyncio
async def test_jira_emits_defect_updated_ws_event_to_workspace_room(api_db: ApiDb) -> None:
    """成功的同步会在 ``workspace:<id>`` 上发布 ``defect.updated``。"""
    seeded = await _seed(api_db, slug="jw-ws", initial_status=DefectStatus.OPEN)

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    ws_redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    received: list[bytes] = []

    pubsub = ws_redis.pubsub()
    await pubsub.subscribe(f"workspace:{seeded.workspace_id}")

    async def _drain() -> None:
        await pubsub.get_message(ignore_subscribe_messages=False, timeout=1.0)
        for _ in range(5):
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if msg is not None:
                received.append(msg["data"])
                return

    app = _build_app(api_db, redis=dedup, ws_redis=ws_redis)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(status_name="In Progress"),
            )
            await _drain()
    await pubsub.aclose()  # type: ignore[no-untyped-call]
    await ws_redis.aclose()  # type: ignore[no-untyped-call]
    await dedup.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 202
    assert received, "WS publish must land on the workspace:<id> channel"
    decoded = received[0].decode()
    assert "defect.updated" in decoded
    assert seeded.defect.id in decoded


# ---------------------------------------------------------------------------
# 跨工作区隔离
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_jira_cross_workspace_defect_not_visible_to_other_workspace_returns_200_ignored(
    api_db: ApiDb,
) -> None:
    """绑定到工作区 A 的 Jira 消息密钥不能修改工作区 B 的缺陷。"""
    # 工作区 A: 注册了 Jira 集成 + 秘钥。
    seeded_a = await _seed(api_db, slug="jw-isol-a", issue_key="ALPHA-1")
    # Workspace B: 拥有一个与同一个 Jira 问题键关联的缺陷但
    # 属于不同工作区的 external_issues 行会违反
    # 因此我们使用一个不同的键。
    user_b = await api_db.seed_user(email="jw-isol-b@example.com")
    ws_b = await api_db.member_workspace(user_b, slug="jw-isol-b")
    # 在第二个工作区的缺陷“listener”上预固定 `public_id`
    # 为每个新的工作区生成 ``SUIT-1000``，并保留该列。
    # 全局唯一约束，因此直接调用add_all会与第一个工作区自动生成的`SUIT-1000`冲突。
    # 第一个工作区的自动分配的 `SUIT-1000`。
    defect_b = Defect(
        workspace_id=ws_b.id,
        public_id="SUIT-ISOL-B-1",
        title="b-side",
        severity=Severity.LOW,
        status=DefectStatus.OPEN,
        created_by="auto",
        agent_diagnosis_kind=DiagnosisKind.MANUAL_TRIAGE,
    )
    await api_db.add_all([defect_b])
    await api_db.add_all(
        [
            ExternalIssue(
                defect_id=defect_b.id,
                provider="jira",
                external_id="BETA-1",
                external_url="https://x/browse/BETA-1",
            )
        ]
    )

    server = fakeredis.FakeServer()
    dedup = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, redis=dedup)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            # 使用 workspace A 的密钥但目标为 workspace B 的问题键。
            resp = await c.post(
                f"/api/v1/webhooks/jira?secret={_VALID_SECRET}",
                json=_issue_updated_payload(issue_key="BETA-1", status_name="In Progress"),
            )
    await dedup.aclose()  # type: ignore[no-untyped-call] 解析器找到工作区A的缺陷... 但BETA-1由B拥有，因此工作区范围的JOIN返回空 → `unknown_issue`。
    # 工作区A自身的缺陷未受影响（其键为ALPHA-1）。
    # workspace-scoped JOIN 返回 nothing → ``unknown_issue``.
    assert resp.status_code == 200
    assert resp.json() == {"ignored": True, "reason": "unknown_issue"}
    # """工作区 + Jira集成（URL密钥 + 调用适配器凭据）+ 缺陷（可选的外部问题链接）。"""
    refreshed_a = await _fetch_defect(api_db, seeded_a.defect.id)
    assert refreshed_a is not None
    assert refreshed_a.status == DefectStatus.OPEN
    refreshed_b = await _fetch_defect(api_db, defect_b.id)
    assert refreshed_b is not None
    assert refreshed_b.status == DefectStatus.OPEN
