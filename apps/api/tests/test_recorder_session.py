"""针对实时浏览器录制器的测试（M2任务4）。

使用MOCKED :class:`McpInvoker`（无浏览器）和一个进程内 ``fakeredis`` 进行pub/sub的真正数据库，驱动录制器端到端运行。HTTP端点测试启动/最终化/取消合同（包括410过期和404跨工作区的门禁）；管理级别的行为（追加持久性、屏蔽、空闲过期）直接被测试，因此不需要一个真实的工作区客户端来推送事件。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import fakeredis.aioredis
import pytest
import pytest_asyncio
import divine_api.routers.generators as generators_router
from sqlalchemy import select, update
from divine_agent.generators.recorder import RecorderSessionManager
from divine_api.auth.db import get_async_session
from divine_api.auth.manager import current_active_user
from divine_api.main import create_app
from divine_db.models.case import TestCase
from divine_db.models.recorder_session import RecorderSession
from divine_db.repositories.recorder_sessions import RecorderSessionRepo
from divine_mcp.models import McpToolResult
from divine_shared.domain.enums import CaseSource, CaseStatus, Role
from divine_shared.schemas.generator_input import (
    RecorderEvent,
    RecorderEventKind,
)

if TYPE_CHECKING:
    from api_harness import ApiDb
    from fastapi import FastAPI
    from httpx import AsyncClient
    from divine_db.models.user import User
    from divine_mcp.invoker import InvokeContext

_START_URL = "https://app.test/login"


class _FakeInvoker:
    """记录调用；开始/停止记录返回空（无跟踪）。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def invoke(
        self,
        *,
        explicit_provider: str | None,
        tool: str,
        arguments: dict[str, object],
        ctx: InvokeContext,
    ) -> McpToolResult:
        self.calls.append(tool)
        return McpToolResult(ok=True, output={}, duration_ms=1)


@pytest_asyncio.fixture
async def fake_redis() -> AsyncIterator[object]:
    """进程内Redis。类型为 ``object``，因为pre-commit mypy钩子没有拉取 ``fakeredis`` 的类型提示（会引发 ``no-any-unimported`` 错误）。"""
    server = fakeredis.FakeServer()
    client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture(autouse=True)
def _mock_invoker(monkeypatch: pytest.MonkeyPatch) -> _FakeInvoker:
    """用录制的假对象替换路由器的调用者连线。"""
    invoker = _FakeInvoker()
    monkeypatch.setattr(
        generators_router,
        "_build_mcp_invoker",
        lambda workspace_id, request: invoker,
    )
    return invoker


def _build_app(api_db: ApiDb, user: User, redis: object) -> FastAPI:
    """create_app() 通过会话覆盖、当前用户和 fakeredis。

    ``ws_redis`` 被设置为使 recorder 端点可以发布消息，但不会运行生命周期（不使用 :class:`WsConnectionManager` 背景监听器）——这些 HTTP 测试从不打开 WS，否则绑定到已完成测试事件循环的监听器会污染下一个测试的数据库引擎。
    """
    app = create_app()
    app.state.ws_redis = redis

    async def _override_session() -> AsyncIterator[object]:
        async with api_db.maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    app.dependency_overrides[current_active_user] = lambda: user
    return app


@asynccontextmanager
async def _client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """生成绑定到 ``app`` 但不运行其生命周期的 httpx 客户端。"""
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def _seed_project_suite(
    api_db: ApiDb, ws_id: str, *, slug: str = "rec-proj"
) -> tuple[str, str]:
    """创建一个项目+测试集；返回 (项目_id, 测试集_id)。"""
    from divine_db.models.project import Project, Suite

    await api_db.seed_ready_llm(ws_id)
    async with api_db.maker() as session:
        project = Project(workspace_id=ws_id, slug=slug, name="P")
        session.add(project)
        await session.flush()
        suite = Suite(project_id=project.id, name="S", order=0)
        session.add(suite)
        await session.commit()
        return project.id, suite.id


async def _start(client: AsyncClient, ws_id: str, project_id: str) -> dict[str, object]:
    resp = await client.post(
        "/api/v1/generators/recorder/sessions",
        headers={"X-Workspace-Id": ws_id},
        json={"project_id": project_id, "start_url": _START_URL},
    )
    assert resp.status_code == 200, resp.text
    body: dict[str, object] = resp.json()
    return body


# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_session_creates_row(api_db: ApiDb, fake_redis: object) -> None:
    user = await api_db.seed_user(email="rec-start@example.com")
    ws = await api_db.member_workspace(user, slug="rec-start-ws")
    project_id, _suite_id = await _seed_project_suite(api_db, ws.id)

    app = _build_app(api_db, user, fake_redis)
    async with _client(app) as c:
        body = await _start(c, ws.id, project_id)

    assert body["ws_room"] == f"recorder:{body['session_id']}"
    async with api_db.maker() as session:
        row = await session.scalar(
            select(RecorderSession).where(RecorderSession.id == body["session_id"])
        )
        assert row is not None
        assert row.status == "active"
        assert row.workspace_id == ws.id


@pytest.mark.asyncio
async def test_append_event_persists(api_db: ApiDb, fake_redis: object) -> None:
    user = await api_db.seed_user(email="rec-append@example.com")
    ws = await api_db.member_workspace(user, slug="rec-append-ws")
    project_id, _suite_id = await _seed_project_suite(api_db, ws.id)

    async with api_db.maker() as session:
        invoker = _FakeInvoker()
        mgr = RecorderSessionManager(invoker, RecorderSessionRepo(session), fake_redis)  # type: ignore[arg-type]
        row, _ = await mgr.start(
            ws.id,
            str(user.id),
            _start_request(project_id),
        )
        await session.commit()
        sid = row.id

    async with api_db.maker() as session:
        mgr = RecorderSessionManager(_FakeInvoker(), RecorderSessionRepo(session), fake_redis)  # type: ignore[arg-type] 强制会话超出其 TTL，并标记为过期（就像清理操作一样）。
        for i in range(3):
            await mgr.append_event(
                sid,
                ws.id,
                RecorderEvent(
                    kind=RecorderEventKind.CLICK,
                    timestamp=datetime.now(tz=UTC),
                    selector=f"#btn-{i}",
                ),
            )
        await session.commit()

    async with api_db.maker() as session:
        row2 = await session.scalar(select(RecorderSession).where(RecorderSession.id == sid))
        assert row2 is not None
        assert len(row2.captured_events_json) == 3


@pytest.mark.asyncio
async def test_finalize_emits_case_with_steps_per_event(api_db: ApiDb, fake_redis: object) -> None:
    user = await api_db.seed_user(email="rec-fin@example.com")
    ws = await api_db.member_workspace(user, slug="rec-fin-ws")
    project_id, suite_id = await _seed_project_suite(api_db, ws.id)

    app = _build_app(api_db, user, fake_redis)
    async with _client(app) as c:
        body = await _start(c, ws.id, project_id)
        sid = str(body["session_id"])

        await _append_via_manager(api_db, fake_redis, sid, ws.id, _four_events())

        resp = await c.post(
            f"/api/v1/generators/recorder/sessions/{sid}/finalize",
            headers={"X-Workspace-Id": ws.id},
            json={"target_suite_id": suite_id, "name": "Recorded login"},
        )
    assert resp.status_code == 200, resp.text
    detail = resp.json()
    assert detail["source"] == CaseSource.RECORDER.value
    assert len(detail["steps"]) == 4

    async with api_db.maker() as session:
        case = await session.scalar(select(TestCase).where(TestCase.suite_id == suite_id))
        assert case is not None
        assert case.status is CaseStatus.DRAFT
        row = await session.scalar(select(RecorderSession).where(RecorderSession.id == sid))
        assert row is not None
        assert row.status == "finalized"
        assert row.finalized_case_id == case.id


@pytest.mark.asyncio
async def test_finalize_masks_password_field(api_db: ApiDb, fake_redis: object) -> None:
    user = await api_db.seed_user(email="rec-mask@example.com")
    ws = await api_db.member_workspace(user, slug="rec-mask-ws")
    project_id, suite_id = await _seed_project_suite(api_db, ws.id)

    app = _build_app(api_db, user, fake_redis)
    async with _client(app) as c:
        body = await _start(c, ws.id, project_id)
        sid = str(body["session_id"])
        await _append_via_manager(
            api_db,
            fake_redis,
            sid,
            ws.id,
            [
                RecorderEvent(
                    kind=RecorderEventKind.TYPE,
                    timestamp=datetime.now(tz=UTC),
                    selector="#password",
                    text="hunter2-secret",
                    masked=True,
                )
            ],
        )
        resp = await c.post(
            f"/api/v1/generators/recorder/sessions/{sid}/finalize",
            headers={"X-Workspace-Id": ws.id},
            json={"target_suite_id": suite_id, "name": "Masked"},
        )
    assert resp.status_code == 200, resp.text
    steps = resp.json()["steps"]
    type_step = next(s for s in steps if "#password" in s.get("action", ""))
    assert "{{password}}" in type_step["code"]
    assert "hunter2-secret" not in type_step["code"]


@pytest.mark.asyncio
async def test_finalize_after_expired_returns_410(api_db: ApiDb, fake_redis: object) -> None:
    user = await api_db.seed_user(email="rec-exp@example.com")
    ws = await api_db.member_workspace(user, slug="rec-exp-ws")
    project_id, suite_id = await _seed_project_suite(api_db, ws.id)

    app = _build_app(api_db, user, fake_redis)
    async with _client(app) as c:
        body = await _start(c, ws.id, project_id)
        sid = str(body["session_id"])
        # 所有者在工作区 A 中启动一个会话。
        async with api_db.maker() as session:
            await session.execute(
                update(RecorderSession)
                .where(RecorderSession.id == sid)
                .values(status="expired", expires_at=datetime.now(tz=UTC) - timedelta(minutes=1))
            )
            await session.commit()
        resp = await c.post(
            f"/api/v1/generators/recorder/sessions/{sid}/finalize",
            headers={"X-Workspace-Id": ws.id},
            json={"target_suite_id": suite_id, "name": "x"},
        )
    assert resp.status_code == 410


@pytest.mark.asyncio
async def test_double_finalize_returns_410(api_db: ApiDb, fake_redis: object) -> None:
    user = await api_db.seed_user(email="rec-dbl@example.com")
    ws = await api_db.member_workspace(user, slug="rec-dbl-ws")
    project_id, suite_id = await _seed_project_suite(api_db, ws.id)

    app = _build_app(api_db, user, fake_redis)
    async with _client(app) as c:
        body = await _start(c, ws.id, project_id)
        sid = str(body["session_id"])
        await _append_via_manager(api_db, fake_redis, sid, ws.id, _four_events())
        first = await c.post(
            f"/api/v1/generators/recorder/sessions/{sid}/finalize",
            headers={"X-Workspace-Id": ws.id},
            json={"target_suite_id": suite_id, "name": "one"},
        )
        assert first.status_code == 200, first.text
        second = await c.post(
            f"/api/v1/generators/recorder/sessions/{sid}/finalize",
            headers={"X-Workspace-Id": ws.id},
            json={"target_suite_id": suite_id, "name": "two"},
        )
    assert second.status_code == 410


@pytest.mark.asyncio
async def test_cancel_session_marks_cancelled(api_db: ApiDb, fake_redis: object) -> None:
    user = await api_db.seed_user(email="rec-cancel@example.com")
    ws = await api_db.member_workspace(user, slug="rec-cancel-ws")
    project_id, _suite_id = await _seed_project_suite(api_db, ws.id)

    app = _build_app(api_db, user, fake_redis)
    async with _client(app) as c:
        body = await _start(c, ws.id, project_id)
        sid = str(body["session_id"])
        resp = await c.delete(
            f"/api/v1/generators/recorder/sessions/{sid}",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 204
    async with api_db.maker() as session:
        row = await session.scalar(select(RecorderSession).where(RecorderSession.id == sid))
        assert row is not None and row.status == "cancelled"


@pytest.mark.asyncio
async def test_cross_workspace_session_returns_404(api_db: ApiDb, fake_redis: object) -> None:
    owner = await api_db.seed_user(email="rec-owner@example.com")
    ws_a = await api_db.member_workspace(owner, slug="rec-a-ws")
    project_id, _ = await _seed_project_suite(api_db, ws_a.id)

    intruder = await api_db.seed_user(email="rec-intruder@example.com")
    ws_b = await api_db.member_workspace(intruder, slug="rec-b-ws")
    _pb, suite_b = await _seed_project_suite(api_db, ws_b.id, slug="rec-b-proj")

    # 入侵者（工作区 B）尝试完成 A 的会话 → 404，而不是 403。
    app_owner = _build_app(api_db, owner, fake_redis)
    async with _client(app_owner) as c:
        body = await _start(c, ws_a.id, project_id)
        sid = str(body["session_id"])

    # 入侵者（工作区 B）尝试结束 A 的会话 → 404，而不是 403。
    app_intruder = _build_app(api_db, intruder, fake_redis)
    async with _client(app_intruder) as c:
        resp = await c.post(
            f"/api/v1/generators/recorder/sessions/{sid}/finalize",
            headers={"X-Workspace-Id": ws_b.id},
            json={"target_suite_id": suite_b, "name": "stolen"},
        )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_expire_idle_sessions_background(api_db: ApiDb, fake_redis: object) -> None:
    user = await api_db.seed_user(email="rec-sweep@example.com")
    ws = await api_db.member_workspace(user, slug="rec-sweep-ws")
    project_id, _suite_id = await _seed_project_suite(api_db, ws.id)

    invoker = _FakeInvoker()
    async with api_db.maker() as session:
        mgr = RecorderSessionManager(invoker, RecorderSessionRepo(session), fake_redis)  # type: ignore[arg-type] 将过期的会话回溯到其 TTL 之外。
        fresh, _ = await mgr.start(ws.id, str(user.id), _start_request(project_id))
        stale, _ = await mgr.start(ws.id, str(user.id), _start_request(project_id))
        await session.commit()
        # 将过时的那一个回溯到其 TTL 过期时间之后。
        await session.execute(
            update(RecorderSession)
            .where(RecorderSession.id == stale.id)
            .values(expires_at=datetime.now(tz=UTC) - timedelta(minutes=5))
        )
        await session.commit()
        fresh_id, stale_id = fresh.id, stale.id

    async with api_db.maker() as session:
        mgr = RecorderSessionManager(invoker, RecorderSessionRepo(session), fake_redis)  # type: ignore[arg-type]
        count = await mgr.expire_idle_sessions()
        await session.commit()
    assert count == 1
    assert "browser.stop_recording" in invoker.calls

    async with api_db.maker() as session:
        rows = {
            r.id: r.status
            for r in (
                await session.scalars(
                    select(RecorderSession).where(RecorderSession.id.in_([fresh_id, stale_id]))
                )
            ).all()
        }
    assert rows[stale_id] == "expired"
    assert rows[fresh_id] == "active"


@pytest.mark.asyncio
async def test_start_viewer_role_forbidden(api_db: ApiDb, fake_redis: object) -> None:
    user = await api_db.seed_user(email="rec-viewer@example.com")
    ws = await api_db.seed_workspace(slug="rec-viewer-ws", name="V")
    await api_db.seed_membership(workspace_id=ws.id, user_id=user.id, role=Role.VIEWER)
    project_id, _suite_id = await _seed_project_suite(api_db, ws.id)

    app = _build_app(api_db, user, fake_redis)
    async with _client(app) as c:
        resp = await c.post(
            "/api/v1/generators/recorder/sessions",
            headers={"X-Workspace-Id": ws.id},
            json={"project_id": project_id, "start_url": _START_URL},
        )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_start_session_without_redis_succeeds_in_local_bundle(
    api_db: ApiDb,
) -> None:
    """#234 回归问题：在本地捆绑包模式（ws_redis=None）下，录制器不应返回503错误。"""
    user = await api_db.seed_user(email="rec-no-redis@example.com")
    ws = await api_db.member_workspace(user, slug="rec-no-redis-ws")
    project_id, _suite_id = await _seed_project_suite(api_db, ws.id)

    app = _build_app(api_db, user, redis=None)
    async with _client(app) as c:
        body = await _start(c, ws.id, project_id)

    assert body["session_id"]
    assert body["ws_room"] == f"recorder:{body['session_id']}"
    async with api_db.maker() as session:
        row = await session.scalar(
            select(RecorderSession).where(RecorderSession.id == body["session_id"])
        )
        assert row is not None
        assert row.status == "active"


@pytest.mark.asyncio
async def test_append_recorder_event_endpoint(
    api_db: ApiDb,
) -> None:
    """实时的浏览器/代码生成事件可以通过 HTTP 推送到活动会话中."""
    user = await api_db.seed_user(email="rec-append@example.com")
    ws = await api_db.member_workspace(user, slug="rec-append-ws")
    project_id, _suite_id = await _seed_project_suite(api_db, ws.id)

    app = _build_app(api_db, user, redis=None)
    async with _client(app) as c:
        body = await _start(c, ws.id, project_id)
        sid = str(body["session_id"])

        resp = await c.post(
            f"/api/v1/generators/recorder/sessions/{sid}/events",
            headers={"X-Workspace-Id": ws.id},
            json={
                "kind": "click",
                "selector": "button#login",
                "timestamp": "2026-05-29T08:00:00Z",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        assert resp.json()["count"] == 1

    async with api_db.maker() as session:
        row = await session.scalar(select(RecorderSession).where(RecorderSession.id == sid))
        assert row is not None
        assert len(row.events) == 1
        assert row.events[0]["kind"] == "click"
        assert row.events[0]["selector"] == "button#login"


# ---------------------------------------------------------------------------
# 辅助工具


def _start_request(project_id: str):  # type: ignore[no-untyped-def]
    from divine_shared.schemas.generator_input import RecorderSessionStartRequest

    return RecorderSessionStartRequest(project_id=project_id, start_url=_START_URL)


def _four_events() -> list[RecorderEvent]:
    now = datetime.now(tz=UTC)
    return [
        RecorderEvent(kind=RecorderEventKind.NAVIGATE, timestamp=now, url=_START_URL),
        RecorderEvent(kind=RecorderEventKind.TYPE, timestamp=now, selector="#email", text="a@b.io"),
        RecorderEvent(
            kind=RecorderEventKind.TYPE,
            timestamp=now,
            selector="#password",
            text="secret",
            masked=True,
        ),
        RecorderEvent(kind=RecorderEventKind.CLICK, timestamp=now, selector="#submit"),
    ]


async def _append_via_manager(
    api_db: ApiDb,
    redis: object,
    session_id: str,
    workspace_id: str,
    events: list[RecorderEvent],
) -> None:
    async with api_db.maker() as session:
        mgr = RecorderSessionManager(_FakeInvoker(), RecorderSessionRepo(session), redis)  # type: ignore[arg-type]
        for event in events:
            await mgr.append_event(session_id, workspace_id, event)
        await session.commit()


@pytest.fixture(autouse=True)
def _recorder_without_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Session lifecycle tests use synthetic events and never need a desktop browser."""
    monkeypatch.setattr("divine_agent.generators.browser_launcher.is_display_available", lambda: False)
