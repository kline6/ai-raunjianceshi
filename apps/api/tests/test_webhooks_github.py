"""``POST /api/v1/webhooks/github`` 的测试（M1d-16）。

覆盖了计划-05b §M1d-16 中列出的矩阵：ping、推送正常路径、HMAC 不匹配（错误 + 缺失）、三种触发 PR 动作、PR ``closed`` 被忽略、未知仓库 404、60 秒内重复被忽略、推送与 PR 头的独立执行结果，以及审核行写入。

测试用例的实现类似于 ``test_webhooks_gitlab``：一个录制用的 ``_RecordingArq`` 纽替换了 ARQ 依赖，而 ``fakeredis.aioredis`` 替换了去重 Redis 依赖，因此接收器永远不会打开真实的代理。
"""

# mypy: warn_unused_ignores=False
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import fakeredis
import fakeredis.aioredis
import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from divine_api.deps.arq import get_arq
from divine_api.deps.dedup_redis import get_dedup_redis
from divine_db.models.audit import AuditLog
from divine_db.models.case import CaseTag, TestCase, TestStep
from divine_db.models.integration import Integration
from divine_db.models.project import Project, Suite
from divine_db.models.run import Run
from divine_shared.domain.enums import (
    CaseSource,
    IntegrationKind,
    RunTrigger,
    TargetKind,
)

if TYPE_CHECKING:
    from api_harness import ApiDb


_VALID_SECRET = "ghsec-fixture-shhh"
_WRONG_SECRET = "ghsec-wrong-fixture"
_REPO_FULL_NAME = "octo/sample"


# ---------------------------------------------------------------------------
# 录制 ARQ 模块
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


# ---------------------------------------------------------------------------
# 播种辅助工具
# ---------------------------------------------------------------------------


@dataclass
class _Seeded:
    workspace_id: str
    project: Project
    suite: Suite
    case: TestCase
    integration: Integration


async def _seed(
    api_db: ApiDb,
    *,
    slug: str,
    case_public_id: str,
    secret: str = _VALID_SECRET,
    repo: str = _REPO_FULL_NAME,
    with_smoke_tag: bool = True,
    pin_gating_suite: bool = False,
    integration_kind: IntegrationKind = IntegrationKind.GITHUB,
) -> _Seeded:
    """创建工作区 + 项目 + 测试集 + 用例 + GitHub 集成."""
    user = await api_db.seed_user(email=f"{slug}@example.com")
    ws = await api_db.member_workspace(user, slug=slug)
    project = Project(workspace_id=ws.id, slug=f"{slug}-p", name="P")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="S", order=0)
    await api_db.add_all([suite])
    if pin_gating_suite:
        async with api_db.maker() as session:
            row = await session.get(Project, project.id)
            assert row is not None
            row.gating_suite_id = suite.id
            await session.commit()
            await session.refresh(row)
            project = row
    case = TestCase(suite_id=suite.id, public_id=case_public_id, name="c", source=CaseSource.MANUAL)
    await api_db.add_all([case])
    step = TestStep(
        case_id=case.id,
        order=1,
        action="GET /ping",
        expected="200",
        mcp_provider="api-http-mcp",
        target_kind=TargetKind.BE_REST,
    )
    await api_db.add_all([step])
    if with_smoke_tag:
        await api_db.add_all([CaseTag(case_id=case.id, tag="smoke")])

    integration = Integration(
        workspace_id=ws.id,
        kind=integration_kind,
        name="GitHub",
        config={"local_project_id": project.id, "github_repo": repo},
        secrets_encrypted=secret,
    )
    await api_db.add_all([integration])
    await api_db.seed_ready_llm(ws.id)
    return _Seeded(
        workspace_id=ws.id,
        project=project,
        suite=suite,
        case=case,
        integration=integration,
    )


def _sign(body: bytes, *, secret: str = _VALID_SECRET) -> str:
    """计算 ``body`` 的 ``X-Hub-Signature-256`` 头部值."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _push_payload(
    *, branch: str = "main", commit_sha: str = "a" * 40, repo: str = _REPO_FULL_NAME
) -> dict[str, Any]:
    return {
        "ref": f"refs/heads/{branch}",
        "before": "0" * 40,
        "after": commit_sha,
        "deleted": False,
        "repository": {
            "id": 9876,
            "full_name": repo,
            "name": repo.split("/")[-1],
        },
    }


def _pr_payload(
    *,
    action: str,
    number: int = 7,
    commit_sha: str = "b" * 40,
    branch: str = "feature/x",
    repo: str = _REPO_FULL_NAME,
) -> dict[str, Any]:
    return {
        "action": action,
        "number": number,
        "pull_request": {
            "number": number,
            "head": {"sha": commit_sha, "ref": branch},
        },
        "repository": {"id": 9876, "full_name": repo, "name": repo.split("/")[-1]},
    }


def _build_app(api_db: ApiDb, *, user: Any, arq: _RecordingArq, redis: Any) -> Any:
    app = api_db.app_for(user)

    async def _override_arq() -> _RecordingArq:
        return arq

    async def _override_redis() -> Any:
        return redis

    app.dependency_overrides[get_arq] = _override_arq
    app.dependency_overrides[get_dedup_redis] = _override_redis
    return app


def _post_bytes(payload: dict[str, Any]) -> bytes:
    """序列化 ``payload`` 为接收方将要签名的确切字节流."""
    # 使用 ``separators=(",", ":")`` 以便我们计算的 HMAC 与 ``httpx`` 发送的字节相同；我们在下面通过 ``content=`` 传递相同的字节。
    # ``httpx`` 将发送请求；我们通过 `content=` 传递相同的字节。
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_github_ping_returns_pong(api_db: ApiDb) -> None:
    """带有有效 HMAC 的 ``ping`` 事件返回 200 ``{pong: true}``（无执行）。"""
    await _seed(api_db, slug="gh-ping", case_public_id="TC-GH-PING")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes({"zen": "Keep it logically awesome.", "hook_id": 1})
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(body),
                    "X-GitHub-Event": "ping",
                    "X-GitHub-Delivery": "delivery-1",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"pong": True}
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_github_push_with_valid_hmac_enqueues_gating_run(api_db: ApiDb) -> None:
    """``push`` 事件带有有效的 HMAC → 202 + ARQ 入队 + 正确的分支/SHA."""
    seeded = await _seed(api_db, slug="gh-push-ok", case_public_id="TC-GH1")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes(_push_payload(branch="main", commit_sha="a" * 40))
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(body),
                    "X-GitHub-Event": "push",
                    "X-GitHub-Delivery": "delivery-push-1",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call] 验证运行是否携带正确的分支/提交/触发字段。
    assert resp.status_code == 202, resp.text
    body_json = resp.json()
    assert body_json["runId"]
    assert body_json["publicId"].startswith("R-")
    assert body_json["statusUrl"].startswith("/api/v1/runs/")
    assert arq.enqueued and arq.enqueued[0][0] == "run_test_case"

    # 验证执行包含了正确的分支/提交/触发字段。
    async with api_db.maker() as session:
        run = await session.get(Run, body_json["runId"])
        assert run is not None
        assert run.trigger == RunTrigger.WEBHOOK
        assert run.triggered_by == "webhook:github"
        assert run.branch == "main"
        assert run.commit_sha == "a" * 40
        assert run.project_id == seeded.project.id


@pytest.mark.asyncio
async def test_github_push_with_invalid_hmac_returns_401(api_db: ApiDb) -> None:
    """错误的HMAC → 即使工作区和仓库有效，也会返回401。"""
    await _seed(api_db, slug="gh-401-hmac", case_public_id="TC-GH2")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes(_push_payload())
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    # 使用错误的密钥签名。
                    "X-Hub-Signature-256": _sign(body, secret=_WRONG_SECRET),
                    "X-GitHub-Event": "push",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 401
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_github_missing_signature_returns_401(api_db: ApiDb) -> None:
    """缺少 ``X-Hub-Signature-256`` 头 → 返回401。"""
    await _seed(api_db, slug="gh-unsigned", case_public_id="TC-GH3")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes(_push_payload())
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-GitHub-Event": "push",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 401
    assert arq.enqueued == []


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_github_pull_request_triggering_actions_enqueue_run(
    api_db: ApiDb, action: str
) -> None:
    """带有 opened/synchronize/reopened 的 ``pull_request`` → 返回202 + 在头SHA上执行。"""
    seeded = await _seed(
        api_db, slug=f"gh-pr-{action}", case_public_id=f"TC-PR-{action[:1].upper()}"
    )

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    pr_sha = "c" * 40
    body = _post_bytes(_pr_payload(action=action, commit_sha=pr_sha, branch="feature/y"))
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(body),
                    "X-GitHub-Event": "pull_request",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call] 审计行携带 pull_request_number。
    assert resp.status_code == 202, resp.text
    body_json = resp.json()
    assert body_json["runId"]

    async with api_db.maker() as session:
        run = await session.get(Run, body_json["runId"])
        assert run is not None
        assert run.commit_sha == pr_sha
        assert run.branch == "feature/y"
        assert run.project_id == seeded.project.id
        # 审计行包含 pull_request_number。
        rows = (
            await session.scalars(
                select(AuditLog).where(AuditLog.action == "webhook.github.received")
            )
        ).all()
    assert rows, "audit row must be written"
    md = rows[0].metadata_json or {}
    assert md.get("pull_request_number") == 7
    assert md.get("event") == "pull_request"


@pytest.mark.asyncio
async def test_github_pull_request_closed_returns_200_ignored(api_db: ApiDb) -> None:
    """带有 action ``closed`` 的 ``pull_request`` → 返回200 ``unsupported_action`` (无执行)。"""
    await _seed(api_db, slug="gh-pr-closed", case_public_id="TC-PR-CLS")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes(_pr_payload(action="closed"))
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(body),
                    "X-GitHub-Event": "pull_request",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 200
    assert resp.json() == {"ignored": True, "reason": "unsupported_action"}
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_github_unsupported_event_returns_200_ignored(api_db: ApiDb) -> None:
    """我们不处理的事件（例如 ``issues``）→ 返回200 ``unsupported_event``。"""
    await _seed(api_db, slug="gh-unknown-evt", case_public_id="TC-GH-UNK")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes({"action": "opened", "issue": {"number": 1}})
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(body),
                    "X-GitHub-Event": "issues",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 200
    assert resp.json() == {"ignored": True, "reason": "unsupported_event"}
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_github_unknown_repo_returns_404(api_db: ApiDb) -> None:
    """``github_repo`` 不匹配 → 即使HMAC有效，也会返回404。"""
    await _seed(api_db, slug="gh-unknown-repo", case_public_id="TC-GH-RPO")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes(_push_payload(repo="evil/elsewhere"))
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(body),
                    "X-GitHub-Event": "push",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 404
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_github_no_gating_suite_returns_200_ignored(api_db: ApiDb) -> None:
    """没有 gating_suite_id + 没有标记为 smoke 的用例 → 返回200 ``no_gating_suite``。"""
    await _seed(
        api_db,
        slug="gh-no-gating",
        case_public_id="TC-GH-NG",
        with_smoke_tag=False,
        pin_gating_suite=False,
    )

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes(_push_payload())
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(body),
                    "X-GitHub-Event": "push",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 200
    assert resp.json() == {"ignored": True, "reason": "no_gating_suite"}
    assert arq.enqueued == []


@pytest.mark.asyncio
async def test_github_duplicate_within_60s_returns_200_ignored(api_db: ApiDb) -> None:
    """两次在TTL内推送相同的提交 → 只有第一次会入队。"""
    await _seed(api_db, slug="gh-dedup", case_public_id="TC-GH-DD")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes(_push_payload(commit_sha="d" * 40))
    headers = {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": _sign(body),
        "X-GitHub-Event": "push",
    }
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            first = await c.post("/api/v1/webhooks/github", content=body, headers=headers)
            second = await c.post("/api/v1/webhooks/github", content=body, headers=headers)
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert first.status_code == 202, first.text
    assert second.status_code == 200
    assert second.json()["reason"] == "duplicate"
    assert len(arq.enqueued) == 1


@pytest.mark.asyncio
async def test_github_push_and_pr_distinct_commits_produce_distinct_runs(
    api_db: ApiDb,
) -> None:
    """在SHA X处的推送和带有头SHA Y的PR → 入队不同的执行。"""
    await _seed(api_db, slug="gh-pr-push-mix", case_public_id="TC-GH-MIX")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    push_sha = "1" * 40
    pr_sha = "2" * 40
    push_body = _post_bytes(_push_payload(commit_sha=push_sha))
    pr_body = _post_bytes(_pr_payload(action="opened", commit_sha=pr_sha))

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            push_resp = await c.post(
                "/api/v1/webhooks/github",
                content=push_body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(push_body),
                    "X-GitHub-Event": "push",
                },
            )
            pr_resp = await c.post(
                "/api/v1/webhooks/github",
                content=pr_body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(pr_body),
                    "X-GitHub-Event": "pull_request",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert push_resp.status_code == 202, push_resp.text
    assert pr_resp.status_code == 202, pr_resp.text
    assert push_resp.json()["runId"] != pr_resp.json()["runId"]

    async with api_db.maker() as session:
        push_run = await session.get(Run, push_resp.json()["runId"])
        pr_run = await session.get(Run, pr_resp.json()["runId"])
        assert push_run is not None and pr_run is not None
        assert push_run.commit_sha == push_sha
        assert pr_run.commit_sha == pr_sha


@pytest.mark.asyncio
async def test_github_audit_row_written(api_db: ApiDb) -> None:
    """成功的Webhook会写入一个 ``webhook.github.received`` 审计记录。"""
    seeded = await _seed(api_db, slug="gh-audit", case_public_id="TC-GH-AUD")

    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)

    body = _post_bytes(_push_payload(branch="main", commit_sha="e" * 40))
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hub-Signature-256": _sign(body),
                    "X-GitHub-Event": "push",
                    "X-GitHub-Delivery": "delivery-aud-1",
                },
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 202
    async with api_db.maker() as session:
        rows = (
            await session.scalars(
                select(AuditLog).where(
                    AuditLog.action == "webhook.github.received",
                    AuditLog.workspace_id == seeded.workspace_id,
                )
            )
        ).all()
    assert len(rows) == 1
    md = rows[0].metadata_json or {}
    assert md.get("integration_id") == seeded.integration.id
    assert md.get("branch") == "main"
    assert md.get("commit_sha") == "e" * 40
    assert md.get("event") == "push"
    assert md.get("delivery") == "delivery-aud-1"
    assert md.get("repository") == _REPO_FULL_NAME


@pytest.mark.asyncio
async def test_github_hmac_constant_time_helper_used(api_db: ApiDb) -> None:
    """验证接收方是否使用了 :func:`hmac.compare_digest` 而不是 ``==``。

    我们检查验证器的源字符串以确保未来重构不会默默地移除常量时间防护。这在错误的 HMAC 401 测试之上增加了一层保险，与 GitLab 的一致性测试相呼应。
    """
    import inspect

    from divine_api.services import webhook_receiver_service

    src = inspect.getsource(webhook_receiver_service.verify_github_hmac)
    assert "compare_digest" in src
    # 确保未签名的路径在集成视图中仍返回 401
    await _seed(api_db, slug="gh-ct-check", case_public_id="TC-GH-CT")
    arq = _RecordingArq()
    server = fakeredis.FakeServer()
    redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=False)
    app = _build_app(api_db, user=None, arq=arq, redis=redis)
    body = _post_bytes(_push_payload())
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.post(
                "/api/v1/webhooks/github",
                content=body,
                headers={"Content-Type": "application/json", "X-GitHub-Event": "push"},
            )
    await redis.aclose()  # type: ignore[no-untyped-call]
    assert resp.status_code == 401
