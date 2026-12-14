"""M1d-8 — ``POST /api/v1/test-cases/:id/run`` 手动运行快捷方式测试。

涵盖 ``docs/API.md §3.3`` 第 204 行 + 计划-05b 任务 M1d-8 的合同：

* 快速路径：202 + ``{runId, publicId, statusUrl, wsRoom}`` 载荷 + 运行行实际上以 ``trigger=MANUAL`` 落地，正确的 project_id，以及一个
引用案例的 ``selection``。
* 未验证的 LLM 缺失 → 409 ``LLM_NOT_READY`` 且没有 ``runs`` 行写入。
* 预飞行未注册 MCP → 404 ``MCP_PROVIDER_NOT_REGISTERED`` 且没有
``runs`` 行写入。
* 来自不同工作区的案例 ID → 404（没有枚举 oracle）。
* 被标记删除的案例 → 404（相同的形状）。
* VIEWER 角色 → 403（角色门禁匹配其他写入端点）。

ARQ 中介被替换为一个录制 stub（从 ``test_runs_create`` 提取），
因此测试永远不会打开真实的 Redis 连接。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from divine_api.deps.arq import get_arq
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run
from divine_shared.domain.enums import CaseSource, Role, RunTrigger, TargetKind

if TYPE_CHECKING:
    from api_harness import ApiDb


# ---------------------------------------------------------------------------
# 录制ARQ占位符（镜像test_runs_create）
# ---------------------------------------------------------------------------


@dataclass
class _RecordingJob:
    job_id: str


@dataclass
class _RecordingArq:
    enqueued: list[tuple[str, tuple[object, ...], dict[str, object]]] = field(default_factory=list)

    async def enqueue_job(self, function: str, *args: object, **kwargs: object) -> _RecordingJob:
        self.enqueued.append((function, args, kwargs))
        return _RecordingJob(job_id=f"job-{len(self.enqueued)}")


def _override_arq(app: Any, arq: _RecordingArq) -> None:
    async def _get_recording_arq() -> _RecordingArq:
        return arq

    app.dependency_overrides[get_arq] = _get_recording_arq


# ---------------------------------------------------------------------------
# 种子助手
# ---------------------------------------------------------------------------


async def _seed_runnable_case(
    api_db: ApiDb,
    ws_id: str,
    *,
    slug: str = "adhoc-p",
    case_public_id: str = "TC-AH1",
    code: str | None = "await page.goto('/login');",
    mcp_provider: str = "playwright-mcp",
    llm_ready: bool = True,
) -> tuple[Project, Suite, TestCase, TestStep]:
    """初始化一个项目 + 测试集 + 案例 + 一个指向打包 MCP 的步骤。

    单独的测试覆盖 ``code=None`` / 自定义 ``mcp_provider`` 以
    测试预飞行验证分支。
    """
    if llm_ready:
        await api_db.seed_ready_llm(ws_id)
    project = Project(workspace_id=ws_id, slug=slug, name="P")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(
        suite_id=suite.id,
        public_id=case_public_id,
        name="Login flow",
        source=CaseSource.MANUAL,
    )
    await api_db.add_all([case])
    step = TestStep(
        case_id=case.id,
        order=0,
        action="Open /login",
        expected="Login form visible",
        code=code,
        mcp_provider=mcp_provider,
        target_kind=TargetKind.FE_WEB,
    )
    await api_db.add_all([step])
    return project, suite, case, step


async def _runs_count(api_db: ApiDb) -> int:
    async with api_db.maker() as session:
        return int(await session.scalar(select(func.count()).select_from(Run)) or 0)


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_adhoc_run_returns_202_with_runId_publicId_statusUrl_wsRoom(
    api_db: ApiDb,
) -> None:
    """快速路径：202 + 四个前端合同字段 + 运行实际入队。"""
    user = await api_db.seed_user(email="adhoc-ok@example.com")
    ws = await api_db.member_workspace(user, slug="adhoc-ok-ws")
    project, _suite, case, _step = await _seed_runnable_case(api_db, ws.id, slug="adhoc-ok-p")

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/test-cases/{case.id}/run",
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert set(body) == {"runId", "publicId", "statusUrl", "wsRoom"}
    assert body["publicId"].startswith("R-")
    assert body["statusUrl"] == f"/runs/{body['publicId']}"
    assert body["wsRoom"] == f"run:{body['runId']}"

    # 验证运行行具有正确的形状。
    async with api_db.maker() as session:
        run = (await session.scalars(select(Run))).one()
    assert run.id == body["runId"]
    assert run.project_id == project.id
    assert run.trigger == RunTrigger.MANUAL
    assert run.name == "Ad-hoc: Login flow"
    selection = run.metadata_json["selection"] if run.metadata_json else None
    assert selection == [{"case_id": case.id}]

    # ARQ 入队调用带有新的运行 ID。
    assert len(arq.enqueued) == 1
    function, args, kwargs = arq.enqueued[0]
    assert function == "run_test_case"
    assert args == (run.id,)
    assert kwargs.get("_queue_name") == "divine:runs"


@pytest.mark.asyncio
async def test_adhoc_run_without_llm_rejected_before_enqueue(
    api_db: ApiDb,
) -> None:
    """未校验的工作区不能创建执行或入队。"""
    user = await api_db.seed_user(email="adhoc-zero@example.com")
    ws = await api_db.member_workspace(user, slug="adhoc-zero-ws")
    _, _, case, _ = await _seed_runnable_case(
        api_db,
        ws.id,
        slug="adhoc-no-llm-p",
        case_public_id="TC-AH2",
        llm_ready=False,
    )

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/test-cases/{case.id}/run",
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "LLM_NOT_READY"
    assert await _runs_count(api_db) == 0
    assert not arq.enqueued


@pytest.mark.asyncio
async def test_adhoc_run_unregistered_mcp_returns_404_no_run_created(
    api_db: ApiDb,
) -> None:
    """步骤中的未注册 MCP → 404 ``MCP_PROVIDER_NOT_REGISTERED`` + 没有运行。"""
    user = await api_db.seed_user(email="adhoc-nomcp@example.com")
    ws = await api_db.member_workspace(user, slug="adhoc-nomcp-ws")
    _, _, case, _ = await _seed_runnable_case(
        api_db,
        ws.id,
        slug="adhoc-nomcp-p",
        case_public_id="TC-AH3",
        mcp_provider="acme-custom-mcp",
    )

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/test-cases/{case.id}/run",
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 404, resp.text
    envelope = resp.json()["detail"]["error"]
    assert envelope["code"] == "MCP_PROVIDER_NOT_REGISTERED"
    assert envelope["details"]["name"] == "acme-custom-mcp"

    assert await _runs_count(api_db) == 0
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_adhoc_run_cross_workspace_returns_404(api_db: ApiDb) -> None:
    """案例位于不同的工作区 → 404（没有枚举 oracle）。"""
    user = await api_db.seed_user(email="adhoc-xws@example.com")
    ws = await api_db.member_workspace(user, slug="adhoc-xws-ws")
    await api_db.seed_ready_llm(ws.id)
    other = await api_db.seed_workspace(slug="adhoc-xws-other", name="Other")
    _, _, case, _ = await _seed_runnable_case(
        api_db, other.id, slug="adhoc-xws-other-p", case_public_id="TC-AH4"
    )

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/test-cases/{case.id}/run",
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 404
    assert await _runs_count(api_db) == 0


@pytest.mark.asyncio
async def test_adhoc_run_soft_deleted_case_returns_404(api_db: ApiDb) -> None:
    """被标记删除的案例对快捷方式运行不可见。"""
    user = await api_db.seed_user(email="adhoc-deleted@example.com")
    ws = await api_db.member_workspace(user, slug="adhoc-deleted-ws")
    _, _, case, _ = await _seed_runnable_case(
        api_db, ws.id, slug="adhoc-deleted-p", case_public_id="TC-AH5"
    )

    # 直接通过会话标记案例——不存在 M1d-8 版本中的软删除端点
    # ，因此设置该列。
    from datetime import UTC, datetime

    from sqlalchemy import update

    async with api_db.maker() as session:
        await session.execute(
            update(TestCase).where(TestCase.id == case.id).values(deleted_at=datetime.now(UTC))
        )
        await session.commit()

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/test-cases/{case.id}/run",
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 404
    assert await _runs_count(api_db) == 0


@pytest.mark.asyncio
async def test_adhoc_run_viewer_returns_403(api_db: ApiDb) -> None:
    """VIEWER 角色是只读的且必须不能触发快捷方式运行。"""
    user = await api_db.seed_user(email="adhoc-viewer@example.com")
    ws = await api_db.seed_workspace(slug="adhoc-viewer-ws", name="ViewerWs")
    await api_db.seed_membership(workspace_id=ws.id, user_id=user.id, role=Role.VIEWER)
    _, _, case, _ = await _seed_runnable_case(
        api_db, ws.id, slug="adhoc-viewer-p", case_public_id="TC-AH6"
    )

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/test-cases/{case.id}/run",
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 403
    assert await _runs_count(api_db) == 0


@pytest.mark.asyncio
async def test_adhoc_run_with_ready_llm_allows_action_only_step(api_db: ApiDb) -> None:
    """验证工作区中的已验证 LLM 允许无代码的动作步骤。"""
    user = await api_db.seed_user(email="adhoc-cloud@example.com")
    ws = await api_db.member_workspace(user, slug="adhoc-cloud-ws")
    _, _, case, _ = await _seed_runnable_case(
        api_db, ws.id, slug="adhoc-cloud-p", case_public_id="TC-AH7", code=None
    )

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                f"/api/v1/test-cases/{case.id}/run",
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 202, resp.text
    assert await _runs_count(api_db) == 1
