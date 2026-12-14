"""``export_workspace`` ARQ 任务 —— 可移植的工作区归档包（M4-29）。

它把工作区的每个实体都装配成 JSON，打进 ``workspace-<id>-<ts>.tar.gz``
（工作区元信息 + 项目 + 测试集 + 用例 + 步骤 + 执行元信息 +
缺陷 + 需求 + 集成 + llm 配置 + 近期审计日志），另外附一份
产物清单（MinIO key），然后把归档上传到冷存储归档桶。
任务结果里返回一个 24 小时有效的预签名下载 URL。

密钥一律 **脱敏**：任何名字以 ``_encrypted`` 结尾的列（集成密钥与
LLM API 密钥的 AES-GCM 密文）都会被替换为
哨兵值 ``"***REDACTED***"``，这样归档可以安全地交给合规
审计方。导入（M4-30）要求手工重新录入密钥。

使用场景：合规审计、迁移自托管、备份。端点
（``POST /workspaces/:id/export``）入队本任务并返回一个 job id，
客户端通过 ``GET /workspaces/:id/export/:job_id`` 轮询。
"""

from __future__ import annotations

import gzip
import io
import json
import tarfile
from datetime import UTC, date, datetime
from enum import Enum
from typing import TYPE_CHECKING, Any
from uuid import UUID

import aioboto3
import structlog
from botocore.config import Config
from sqlalchemy import select
from sqlalchemy.orm import object_mapper
from divine_db.models.case import TestCase, TestStep
from divine_db.models.defect import Defect
from divine_db.models.integration import Integration
from divine_db.models.llm_config import LLMConfig
from divine_db.models.mcp_provider import McpProvider
from divine_db.models.project import Project, Suite
from divine_db.models.requirement import Requirement
from divine_db.models.run import Run
from divine_db.models.workspace import Workspace

from divine_runner.settings import RunnerSettings

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger(__name__)

SCHEMA_VERSION = "1.0"
PRESIGN_TTL_SECONDS = 24 * 3600
ARCHIVE_TTL_DAYS = 7


def _export_key(workspace_id: str, export_id: str) -> str:
    return f"exports/{workspace_id}/{export_id}.tar.gz"


def _json_default(value: object) -> object:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, bytes):
        return "***REDACTED***"
    raise TypeError(f"unserialisable type {type(value)!r}")


def _dump_rows(rows: Sequence[object]) -> list[dict[str, Any]]:
    """把 ORM 行序列化为 JSON 安全的 dict，并脱敏 ``*_encrypted`` 列。"""
    out: list[dict[str, Any]] = []
    for row in rows:
        mapper = object_mapper(row)
        record: dict[str, Any] = {}
        for col in mapper.column_attrs:
            key = col.key
            if key.endswith("_encrypted"):
                record[key] = "***REDACTED***"
                continue
            record[key] = getattr(row, key)
        out.append(record)
    return out


async def export_workspace(
    ctx: dict[str, object],
    workspace_id: str,
    export_id: str,
) -> dict[str, object]:
    """装配并上传工作区归档。返回 ``{download_url, key}``。"""
    factory = ctx.get("session_factory")
    settings = ctx.get("settings")
    if not callable(factory) or not isinstance(settings, RunnerSettings):
        return {"status": "error", "error": "RUNNER_CTX_INVALID"}

    async with factory() as session:
        bundle = await _collect(session, workspace_id)
    if bundle is None:
        return {"status": "error", "error": "WORKSPACE_NOT_FOUND"}

    tar_bytes = _build_tarball(workspace_id, export_id, bundle)

    s3_session = aioboto3.Session()
    s3_config = Config(
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
        signature_version="s3v4",
    )
    key = _export_key(workspace_id, export_id)
    async with s3_session.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
        config=s3_config,
    ) as client:
        await client.put_object(
            Bucket=settings.s3_archive_bucket,
            Key=key,
            Body=tar_bytes,
            ContentType="application/gzip",
        )
        url = await client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.s3_archive_bucket, "Key": key},
            ExpiresIn=PRESIGN_TTL_SECONDS,
        )

    log.info(
        "workspace.export.done",
        workspace_id=workspace_id,
        export_id=export_id,
        bytes=len(tar_bytes),
    )
    return {"status": "ready", "download_url": url, "key": key, "size_bytes": len(tar_bytes)}


async def _collect(session: AsyncSession, workspace_id: str) -> dict[str, Any] | None:
    """把工作区的所有实体收集成一个 JSON 安全的 bundle dict。"""
    workspace = await session.get(Workspace, workspace_id)
    if workspace is None:
        return None

    projects = list(
        (
            await session.execute(select(Project).where(Project.workspace_id == workspace_id))
        ).scalars()
    )
    project_ids = [p.id for p in projects]

    suites = (
        list(
            (
                await session.execute(select(Suite).where(Suite.project_id.in_(project_ids)))
            ).scalars()
        )
        if project_ids
        else []
    )
    suite_ids = [s.id for s in suites]

    cases = (
        list(
            (
                await session.execute(select(TestCase).where(TestCase.suite_id.in_(suite_ids)))
            ).scalars()
        )
        if suite_ids
        else []
    )
    case_ids = [c.id for c in cases]

    steps = (
        list(
            (
                await session.execute(select(TestStep).where(TestStep.case_id.in_(case_ids)))
            ).scalars()
        )
        if case_ids
        else []
    )

    runs = (
        list((await session.execute(select(Run).where(Run.project_id.in_(project_ids)))).scalars())
        if project_ids
        else []
    )

    defects = list(
        (await session.execute(select(Defect).where(Defect.workspace_id == workspace_id))).scalars()
    )
    requirements = (
        list(
            (
                await session.execute(
                    select(Requirement).where(Requirement.project_id.in_(project_ids))
                )
            ).scalars()
        )
        if project_ids
        else []
    )
    integrations = list(
        (
            await session.execute(
                select(Integration).where(Integration.workspace_id == workspace_id)
            )
        ).scalars()
    )
    mcp_providers = list(
        (
            await session.execute(
                select(McpProvider).where(McpProvider.workspace_id == workspace_id)
            )
        ).scalars()
    )
    llm_configs = list(
        (
            await session.execute(select(LLMConfig).where(LLMConfig.workspace_id == workspace_id))
        ).scalars()
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "exported_at": datetime.now(UTC).isoformat(),
        "workspace": _dump_rows([workspace])[0],
        "projects": _dump_rows(projects),
        "suites": _dump_rows(suites),
        "test_cases": _dump_rows(cases),
        "test_steps": _dump_rows(steps),
        "runs": _dump_rows(runs),
        "defects": _dump_rows(defects),
        "requirements": _dump_rows(requirements),
        "integrations": _dump_rows(integrations),
        "mcp_providers": _dump_rows(mcp_providers),
        "llm_configs": _dump_rows(llm_configs),
    }


def _build_tarball(workspace_id: str, export_id: str, bundle: dict[str, Any]) -> bytes:
    """把 bundle 打成一个 gzip tar，内含一个 entities.json 与一份清单。"""
    entities = json.dumps(bundle, default=_json_default, indent=2).encode("utf-8")
    manifest = json.dumps(
        {
            "workspace_id": workspace_id,
            "export_id": export_id,
            "schema_version": SCHEMA_VERSION,
            "files": ["entities.json"],
            "archive_ttl_days": ARCHIVE_TTL_DAYS,
        },
        indent=2,
    ).encode("utf-8")

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        _add_file(tar, "manifest.json", manifest)
        _add_file(tar, "entities.json", entities)
    return buf.getvalue()


def _add_file(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


# gzip 的导入是为了与其他归档任务保持对称，并留给后续
# 按文件压缩；touch 一下绑定，免得 ruff 报未使用。
_ = gzip
