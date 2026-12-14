"""产物上传流水线的测试（M1c Task 13）。

我们直接给 aioboto3 的 S3 客户端打桩，而不用 moto：moto 的 mock S3 打的是
同步的 ``botocore.endpoint`` 路径，拦截不到 ``aiobotocore`` 的异步 endpoint
解析器（botocore 1.40 给 S3 put_object 加上按请求的 SHA-256 校验和 +
``aws-chunked`` 传输编码之后，两套栈就分岔了 —— moto 解不出分块的 body，
aiobotocore 的响应形状也和 moto 的返回对不上）。

用一个异步上下文管理器替换 ``aioboto3.Session.client``，让它返回
记录型桩件，我们因此得到：

* 对 ``put_object`` 调用入参（Bucket、Key、Body、ContentType）的确定性
断言 —— 这与对着真实 S3 断言的内容完全一致，
  * 没有分块编码 / 签名版本漂移，
* 不走网络 —— 测试在 <50ms 内跑完，
* 同一套断言同时覆盖 MinIO + AWS S3（接口面完全一致）。

用 monkeypatch 把 ``ArtifactRepo`` 换成记录器，以便断言上传流水线
透传进 repo 的那些 kwargs。

三个切片：
* 二进制截图往返 —— put_object 落字节 + DB 行，
* 上传文本产物（HAR）—— 文本 body 以 UTF-8 编码进 put_object，
* 空产物列表 —— 不打开 S3 客户端、不写 DB 行（快路径）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from divine_mcp.models import McpArtifact
from divine_runner.settings import RunnerSettings

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------
# 桩件
# ---------------------------------------------------------------------------


class _RecordingS3Client:
    """捕获每次 ``put_object`` 调用的异步 S3 客户端替身。"""

    def __init__(self) -> None:
        self.puts: list[dict[str, Any]] = []

    async def put_object(self, **kwargs: Any) -> dict[str, Any]:
        self.puts.append(kwargs)
        return {"ETag": f'"etag-{len(self.puts)}"'}


@pytest.fixture()
def recording_s3(monkeypatch: pytest.MonkeyPatch) -> _RecordingS3Client:
    """替换 ``aioboto3.Session.client``，令其返回记录型 S3 桩件。

    返回共享的客户端，方便测试在 :func:`upload_artifacts` 返回后
    对 puts 列表做断言。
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


@pytest.fixture()
def recording_repo(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """把 ``ArtifactRepo`` 换成一个会记录每次 create_artifact 调用的类。

    返回共享的 ``calls`` 列表，方便测试断言上传流水线
    透传进 repo 的 kwargs（kind、url、size_bytes、mime、
    metadata）。
    """
    calls: list[dict[str, object]] = []

    class _RecorderArtifactRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def create_artifact(self, **kwargs: object) -> MagicMock:
            calls.append(kwargs)
            row = MagicMock()
            row.id = f"art-{len(calls)}"
            return row

    # 上传模块是延迟导入 repo 的；我们直接改源头，这样无论导入顺序如何
    # 延迟导入都会解析到我们的记录器。
    import divine_db.repositories.runs as runs_repo_mod

    monkeypatch.setattr(runs_repo_mod, "ArtifactRepo", _RecorderArtifactRepo)
    return calls


@pytest.fixture()
def runner_settings(monkeypatch: pytest.MonkeyPatch) -> RunnerSettings:
    """RunnerSettings 固定为确定性的测试 bucket + 假凭证。"""
    monkeypatch.setenv("DIVINE_RUNNER_S3_BUCKET", "divine-test-artifacts")
    monkeypatch.setenv("DIVINE_RUNNER_S3_ENDPOINT", "http://localhost:9000")
    monkeypatch.setenv("DIVINE_RUNNER_S3_ACCESS_KEY", "testing")
    monkeypatch.setenv("DIVINE_RUNNER_S3_SECRET_KEY", "testing")
    monkeypatch.setenv("DIVINE_RUNNER_S3_REGION", "us-east-1")
    return RunnerSettings()


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------


async def test_upload_creates_s3_object_and_db_row(
    runner_settings: RunnerSettings,
    recording_s3: _RecordingS3Client,
    recording_repo: list[dict[str, object]],
) -> None:
    """二进制截图往返：put_object 入参与 repo 行都与输入一致。"""
    from divine_runner.artifacts import upload_artifacts

    art = McpArtifact(
        kind="SCREENSHOT",
        filename="step.png",
        content_type="image/png",
        bytes=b"PNG\x89FAKEDATA",
    )
    session = MagicMock()
    ctx: dict[str, object] = {"settings": runner_settings}

    await upload_artifacts(
        session=session,
        ctx=ctx,
        run_id="r1",
        run_step_id="rs1",
        step_order=0,
        artifacts=[art],
    )

    assert len(recording_s3.puts) == 1
    put = recording_s3.puts[0]
    assert put["Bucket"] == "divine-test-artifacts"
    assert put["Key"] == "runs/r1/step-0/screenshot/step.png"
    assert put["Body"] == b"PNG\x89FAKEDATA"
    assert put["ContentType"] == "image/png"

    assert len(recording_repo) == 1
    row = recording_repo[0]
    assert row["run_step_id"] == "rs1"
    assert row["kind"] == "SCREENSHOT"
    assert row["url"] == "s3://divine-test-artifacts/runs/r1/step-0/screenshot/step.png"
    assert row["size_bytes"] == len(b"PNG\x89FAKEDATA")
    assert row["mime_type"] == "image/png"


async def test_upload_text_artifact(
    runner_settings: RunnerSettings,
    recording_s3: _RecordingS3Client,
    recording_repo: list[dict[str, object]],
) -> None:
    """HAR / 控制台日志带的是 ``text`` 而不是字节 —— 上传时按 UTF-8 编码。"""
    from divine_runner.artifacts import upload_artifacts

    payload = '{"log":{"entries":[]}}'
    art = McpArtifact(
        kind="HAR",
        filename="trace.har",
        content_type="application/json",
        text=payload,
    )
    session = MagicMock()
    ctx: dict[str, object] = {"settings": runner_settings}

    await upload_artifacts(
        session=session,
        ctx=ctx,
        run_id="r2",
        run_step_id="rs2",
        step_order=3,
        artifacts=[art],
    )

    assert len(recording_s3.puts) == 1
    put = recording_s3.puts[0]
    assert put["Key"] == "runs/r2/step-3/har/trace.har"
    assert put["Body"] == payload.encode("utf-8")
    assert put["ContentType"] == "application/json"

    assert len(recording_repo) == 1
    assert recording_repo[0]["mime_type"] == "application/json"
    assert recording_repo[0]["size_bytes"] == len(payload.encode("utf-8"))


async def test_no_artifacts_short_circuits(
    runner_settings: RunnerSettings,
    recording_s3: _RecordingS3Client,
    recording_repo: list[dict[str, object]],
) -> None:
    """空列表 → 快路径：不调用 S3，也不写 DB 行。"""
    from divine_runner.artifacts import upload_artifacts

    session = MagicMock()
    ctx: dict[str, object] = {"settings": runner_settings}

    await upload_artifacts(
        session=session,
        ctx=ctx,
        run_id="r3",
        run_step_id="rs3",
        step_order=0,
        artifacts=[],
    )

    assert recording_s3.puts == []
    assert recording_repo == []


async def test_upload_s3_fallback_to_local(
    runner_settings: RunnerSettings,
    recording_repo: list[dict[str, object]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S3 put 失败（例如 endpoint 挂掉）时，上传回退到本地存储。"""
    from divine_runner.artifacts import upload_artifacts

    art = McpArtifact(
        kind="SCREENSHOT",
        filename="fallback.png",
        content_type="image/png",
        bytes=b"PNG_FALLBACK",
    )
    runner_settings.artifacts_dir = str(tmp_path)

    monkeypatch.setenv("DIVINE_ALLOW_LOCAL_FALLBACK", "1")

    # monkeypatch 掉 aioboto3，让它抛连接错误
    class _FailingSession:
        def client(self, *args: object, **kwargs: object) -> object:
            raise RuntimeError("Could not connect to S3 endpoint URL")

    monkeypatch.setattr("aioboto3.Session", _FailingSession)

    session = MagicMock()
    ctx: dict[str, object] = {"settings": runner_settings}

    await upload_artifacts(
        session=session,
        ctx=ctx,
        run_id="r_fallback",
        run_step_id="rs_fallback",
        step_order=0,
        artifacts=[art],
    )

    assert len(recording_repo) == 1
    assert recording_repo[0]["url"] == "local://runs/r_fallback/step-0/screenshot/fallback.png"
    written_file = tmp_path / "runs/r_fallback/step-0/screenshot/fallback.png"
    assert written_file.is_file()
    assert written_file.read_bytes() == b"PNG_FALLBACK"


async def test_upload_s3_fails_without_local_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    runner_settings: RunnerSettings,
    recording_repo: list[dict[str, object]],
) -> None:
    from divine_runner.artifacts import upload_artifacts

    runner_settings.artifacts_backend = "s3"
    runner_settings.s3_endpoint = "http://localhost:9000"
    runner_settings.s3_bucket = "divine-artifacts"
    art = McpArtifact(
        kind="SCREENSHOT",
        filename="screenshot-1.png",
        content_type="image/png",
        bytes=b"PNG_DATA",
    )
    runner_settings.artifacts_dir = str(tmp_path)
    monkeypatch.delenv("DIVINE_ALLOW_LOCAL_FALLBACK", raising=False)

    class _FailingSession:
        def client(self, *args: object, **kwargs: object) -> object:
            raise RuntimeError("Could not connect to S3 endpoint URL")

    monkeypatch.setattr("aioboto3.Session", _FailingSession)

    session = MagicMock()
    ctx: dict[str, object] = {"settings": runner_settings}

    with pytest.raises(RuntimeError, match="Could not connect to S3 endpoint URL"):
        await upload_artifacts(
            session=session,
            ctx=ctx,
            run_id="r_strict",
            run_step_id="rs_strict",
            step_order=0,
            artifacts=[art],
        )
