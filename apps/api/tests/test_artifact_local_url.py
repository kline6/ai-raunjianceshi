"""针对本地模式产物服务的测试（P0项目#3）。

``local://``产物解析为原始流式端点
（``GET /api/v1/runs/:id/artifacts/:artifact_id/raw``）而不是S3预签名URL，并且原始端点从
``DIVINE_ARTIFACTS_DIR``流式传输文件，带有路径遍历防护。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_db.models.case import TestCase
from divine_db.models.project import Project, Suite
from divine_db.models.run import Artifact, Run, RunStep
from divine_db.models.user import User
from divine_db.models.workspace import Workspace
from divine_shared.domain.enums import (
    ArtifactKind,
    CaseSource,
    RunTrigger,
    StepOutcome,
)

if TYPE_CHECKING:
    from pathlib import Path

    from api_harness import ApiDb


async def _seed_run_with_artifact(
    api_db: ApiDb, *, email: str, slug: str, artifact_url: str
) -> tuple[User, Workspace, Run, Artifact]:
    """用户 → 工作区 → 项目 → 测试集 → 用例 → 执行 → 步骤 → 产物."""
    user = await api_db.seed_user(email=email)
    ws = await api_db.member_workspace(user, slug=slug)
    proj = Project(workspace_id=ws.id, slug="p", name="P")
    await api_db.add_all([proj])
    suite = Suite(project_id=proj.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(suite_id=suite.id, public_id="TC-AL1", name="c", source=CaseSource.MANUAL)
    run = Run(
        public_id="RUN-AL1",
        project_id=proj.id,
        name="r",
        trigger=RunTrigger.MANUAL,
    )
    await api_db.add_all([case, run])
    step = RunStep(run_id=run.id, case_id=case.id, step_order=1, outcome=StepOutcome.PASS)
    await api_db.add_all([step])
    art = Artifact(
        run_step_id=step.id,
        kind=ArtifactKind.SCREENSHOT,
        url=artifact_url,
        size_bytes=10,
        mime_type="image/png",
    )
    await api_db.add_all([art])
    return user, ws, run, art


@pytest.mark.asyncio
async def test_local_artifact_resolves_to_raw_endpoint_and_streams(
    api_db: ApiDb, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DIVINE_ARTIFACTS_DIR", str(tmp_path))

    rel = "runs/r1/step-1/screenshot/shot.png"
    user, ws, run, art = await _seed_run_with_artifact(
        api_db, email="art-local@example.com", slug="art-local-ws", artifact_url=f"local://{rel}"
    )

    file_path = tmp_path / rel
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_bytes(b"\x89PNG-local")

    async with api_db.client(user) as c:
        resp = await c.get(
            f"/api/v1/runs/{run.id}/artifacts/{art.id}",
            headers={"X-Workspace-Id": ws.id},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        base = f"/api/v1/runs/{run.id}/artifacts/{art.id}/raw"
        # 原始URL携带workspace作为查询参数，因此浏览器
        # <img>/<video> src（无法发送X-Workspace-Id）仍然可以解析。
        assert body["url"] == f"{base}?workspaceId={ws.id}"

        # 完全按照浏览器的方式获取：不包含X-Workspace-Id头。
        raw = await c.get(body["url"])
        assert raw.status_code == 200
        assert raw.content == b"\x89PNG-local"
        assert raw.headers["content-type"].startswith("image/png")

        # 没有头且没有查询参数 → 仍然400。
        missing = await c.get(base)
        assert missing.status_code == 400


@pytest.mark.asyncio
async def test_raw_endpoint_rejects_path_traversal(
    api_db: ApiDb, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DIVINE_ARTIFACTS_DIR", str(tmp_path))

    user, ws, run, art = await _seed_run_with_artifact(
        api_db,
        email="art-evil@example.com",
        slug="art-evil-ws",
        artifact_url="local://../../etc/passwd",
    )

    async with api_db.client(user) as c:
        raw = await c.get(
            f"/api/v1/runs/{run.id}/artifacts/{art.id}/raw",
            headers={"X-Workspace-Id": ws.id},
        )
        assert raw.status_code == 404
