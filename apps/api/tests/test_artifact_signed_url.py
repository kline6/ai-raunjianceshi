"""测试 `GET /api/v1/runs/:id/artifacts/:artifact_id` (M1c 任务 18)。

将 `aioboto3.Session.client` 贴补以返回一个录制 stub（与 `apps/runner/tests/test_artifacts.py` 中的模式相同）—— moto + aiobotocore 自从 aiobotocore 2.x 采用分块 SHA-256 签名路径以来一直不兼容，因此录制 stub 既更快又更接近实际生产代码发送的内容。

两个断言：
* 响应形状：`{url, expiresInSeconds, kind, mimeType}`（按计划），
* 为下载归因追加一个 `artifact.signed_url` 审计行。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select
from divine_db.models.audit import AuditLog
from divine_db.models.case import TestCase
from divine_db.models.project import Project, Suite
from divine_db.models.run import Artifact, Run, RunStep
from divine_shared.domain.enums import (
    ArtifactKind,
    CaseSource,
    RunTrigger,
    StepOutcome,
)

if TYPE_CHECKING:
    from api_harness import ApiDb


_FAKE_PRESIGNED_URL = (
    "https://minio.example/divine-artifacts/runs/r1/shot.png?X-Amz-Signature=stub"
)


class _RecordingS3Client:
    """录制 `aioboto3` 客户端 stub。仅需 `generate_presigned_url`。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def generate_presigned_url(self, *args: Any, **kwargs: Any) -> str:
        self.calls.append({"args": args, "kwargs": kwargs})
        return _FAKE_PRESIGNED_URL


@pytest.fixture()
def recording_s3(monkeypatch: pytest.MonkeyPatch) -> _RecordingS3Client:
    """将 `aioboto3.Session.client` 贴补以生成录制 S3 stub。

    与运行时的产物上传测试 fixture 保持一致，这样两边都保持一个统一的模式来模拟“S3 在此”。
    """
    stub = _RecordingS3Client()

    @asynccontextmanager
    async def _client_factory(
        _self: object, _service: str, **_kwargs: Any
    ) -> AsyncIterator[_RecordingS3Client]:
        yield stub

    import aioboto3

    monkeypatch.setattr(aioboto3.Session, "client", _client_factory)
    return stub


@pytest.mark.asyncio
async def test_signed_url_returns_presigned_and_audits(
    api_db: ApiDb, recording_s3: _RecordingS3Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DIVINE_S3_PUBLIC_ENDPOINT", "https://minio.example")
    user = await api_db.seed_user(email="art-sign@example.com")
    ws = await api_db.member_workspace(user, slug="art-sign-ws")
    proj = Project(workspace_id=ws.id, slug="p", name="P")
    await api_db.add_all([proj])
    suite = Suite(project_id=proj.id, name="S", order=0)
    await api_db.add_all([suite])
    case = TestCase(suite_id=suite.id, public_id="TC-AS1", name="c", source=CaseSource.MANUAL)
    run = Run(
        public_id="RUN-AS1",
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
        url="s3://divine-artifacts/runs/r1/shot.png",
        size_bytes=10,
        mime_type="image/png",
    )
    await api_db.add_all([art])

    async with api_db.client(user) as c:
        resp = await c.get(
            f"/api/v1/runs/{run.id}/artifacts/{art.id}",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["url"] == _FAKE_PRESIGNED_URL
    assert body["expiresInSeconds"] == 3600
    assert body["kind"] == "SCREENSHOT"
    assert body["mimeType"] == "image/png"

    # 审计行落地；`write_audit` 在元数据中记录了执行 ID。
    async with api_db.maker() as session:
        audit_rows = (
            await session.scalars(select(AuditLog).where(AuditLog.action == "artifact.signed_url"))
        ).all()
    assert len(audit_rows) == 1
    assert audit_rows[0].resource_id == art.id
    assert audit_rows[0].workspace_id == ws.id

    # S3 桩只被调用一次，且带上了解析出的 bucket / key。
    assert len(recording_s3.calls) == 1
    params = recording_s3.calls[0]["kwargs"].get("Params") or {}
    assert params.get("Bucket") == "divine-artifacts"
    assert params.get("Key") == "runs/r1/shot.png"
