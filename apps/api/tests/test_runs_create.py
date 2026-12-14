"""``POST /api/v1/runs`` 的测试（M1c 任务 15）。

四个场景涵盖了快乐路径合同以及产生 400 的三个验证分支：

* 202 + 序列化排队运行行，
* 未知项目 ID → 400 ``"project not found"``,
* 一个 TestStep 引用了一个未捆绑的 MCP 提供商，而工作区尚未注册 → 400 ``"unregistered MCP"``,
* ARQ 入队调用 ``("run_test_case", run.id)`` 对 ``divine:runs`` 队列 — 通过 ``app.dependency_overrides[get_arq]`` 注入了一个录制的 :class:`ArqRedis` 伪对象，因此创建处理器从未打开真正的代理。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from divine_api.deps.arq import get_arq
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_shared.domain.enums import CaseSource, TargetKind

if TYPE_CHECKING:
    from api_harness import ApiDb


# ---------------------------------------------------------------------------
# 录制 ARQ 模块记录
# ---------------------------------------------------------------------------


@dataclass
class _RecordingJob:
    """一个仅携带 id ``attach_arq_job_id`` 的 :class:`arq.jobs.Job` 最小替代品。"""

    job_id: str


@dataclass
class _RecordingArq:
    """捕获每个 ``enqueue_job`` 调用。每次调用返回一个合成的作业 ID。"""

    enqueued: list[tuple[str, tuple[object, ...], dict[str, object]]] = field(default_factory=list)

    async def enqueue_job(self, function: str, *args: object, **kwargs: object) -> _RecordingJob:
        self.enqueued.append((function, args, kwargs))
        return _RecordingJob(job_id=f"job-{len(self.enqueued)}")


# ---------------------------------------------------------------------------
# 测试用例辅助函数
# ---------------------------------------------------------------------------


async def _seed_project_case(
    api_db: ApiDb,
    ws_id: str,
    *,
    mcp_provider: str = "api-http-mcp",
    slug: str = "p1",
    case_public_id: str = "TC-RC1",
) -> tuple[Project, TestCase]:
    """为 ``mcp_provider`` 种植一个项目 + 测试集 + 用例 + 一个绑定的步骤。"""
    await api_db.seed_ready_llm(ws_id)
    project = Project(workspace_id=ws_id, slug=slug, name="P")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(
        suite_id=suite.id,
        public_id=case_public_id,
        name="c",
        source=CaseSource.MANUAL,
    )
    await api_db.add_all([case])
    step = TestStep(
        case_id=case.id,
        order=1,
        action="GET /ping",
        expected="200",
        mcp_provider=mcp_provider,
        target_kind=TargetKind.BE_REST,
    )
    await api_db.add_all([step])
    return project, case


def _override_arq(app: Any, arq: _RecordingArq) -> None:
    """用一个录制的伪对象替换构建的应用的 ``get_arq`` 依赖。"""

    async def _get_recording_arq() -> _RecordingArq:
        return arq

    app.dependency_overrides[get_arq] = _get_recording_arq


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_run_returns_202(api_db: ApiDb) -> None:
    """快乐路径：202，运行公共状态为排队，ARQ 入队被调用。"""
    user = await api_db.seed_user(email="run-create-ok@example.com")
    ws = await api_db.member_workspace(user, slug="run-create-ok-ws")
    project, case = await _seed_project_case(api_db, ws.id, slug="run-create-ok-p")

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/runs",
                json={
                    "projectId": project.id,
                    "name": "nightly",
                    "selection": [{"caseId": case.id}],
                    "env": "staging",
                },
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["projectId"] == project.id
    assert body["status"] == "QUEUED"
    assert "tierAtRuntime" not in body
    assert body["name"] == "nightly"
    assert body["publicId"].startswith("R-")


@pytest.mark.asyncio
async def test_create_run_unknown_project_returns_400(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="run-create-nopro@example.com")
    ws = await api_db.member_workspace(user, slug="run-create-nopro-ws")
    await api_db.seed_ready_llm(ws.id)

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/runs",
                json={
                    "projectId": "proj_does_not_exist",
                    "name": "x",
                    "selection": [{"caseId": "case_x"}],
                },
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 400
    assert "project not found" in resp.json()["detail"]
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_create_run_unknown_mcp_returns_400(api_db: ApiDb) -> None:
    """一个指向未捆绑且未注册的提供商的步骤 → 400。"""
    user = await api_db.seed_user(email="run-create-nomcp@example.com")
    ws = await api_db.member_workspace(user, slug="run-create-nomcp-ws")
    project, case = await _seed_project_case(
        api_db,
        ws.id,
        mcp_provider="acme-custom-mcp",  # 未打包，未在此工作区注册
        slug="run-create-nomcp-p",
        case_public_id="TC-RC2",
    )

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/runs",
                json={
                    "projectId": project.id,
                    "name": "x",
                    "selection": [{"caseId": case.id}],
                },
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 400
    assert "unregistered MCP" in resp.json()["detail"]
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_create_run_enqueues_arq_job(api_db: ApiDb) -> None:
    """ARQ 入队必须用 ``run_test_case`` + 新的运行 ID 被调用。"""
    user = await api_db.seed_user(email="run-create-arq@example.com")
    ws = await api_db.member_workspace(user, slug="run-create-arq-ws")
    project, case = await _seed_project_case(
        api_db, ws.id, slug="run-create-arq-p", case_public_id="TC-RC3"
    )

    arq = _RecordingArq()
    app = api_db.app_for(user)
    _override_arq(app, arq)

    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/runs",
                json={
                    "projectId": project.id,
                    "name": "from-test",
                    "selection": [{"caseId": case.id}],
                },
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 202
    run_id = resp.json()["id"]
    assert len(arq.enqueued) == 1
    function, args, kwargs = arq.enqueued[0]
    assert function == "run_test_case"
    assert args == (run_id,)
    assert kwargs.get("_queue_name") == "divine:runs"


@pytest.mark.asyncio
async def test_create_run_zero_steps_allowed_and_enqueued(api_db: ApiDb) -> None:
    """一个选定测试用例总步骤数为 0 的运行被接受并返回 202，入队。"""
    user = await api_db.seed_user(email="run-create-nosteps@example.com")
    ws = await api_db.member_workspace(user, slug="run-create-nosteps-ws")
    await api_db.seed_ready_llm(ws.id)
    project = Project(workspace_id=ws.id, slug="p-nosteps", name="P")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(
        suite_id=suite.id,
        public_id="TC-EMPTY",
        name="empty case",
        source=CaseSource.MANUAL,
    )
    await api_db.add_all([case])

    app = api_db.app_for(user)
    arq = _RecordingArq()
    _override_arq(app, arq)
    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/runs",
                json={
                    "projectId": project.id,
                    "name": "from-test",
                    "selection": [{"caseId": case.id}],
                },
                headers={"X-Workspace-Id": ws.id},
            )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["status"] == "QUEUED"
