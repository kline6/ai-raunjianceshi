"""``rotate_audit_logs`` ARQ 定时任务 —— 审计日志归档 + DB 膨胀防护（M4-32）。

每天运行一次（在 :class:`~divine_runner.worker.WorkerSettings` 中配置为 cron）。
早于 ``DIVINE_AUDIT_LOG_RETENTION_DAYS``（默认 365 天）的审计行会
从热表 ``audit_logs`` 移入 MinIO 冷存储，每个工作区每个自然月
一个 gzip 压缩的 JSONL 对象：

    s3://<archive-bucket>/audit/<workspace_id>/<YYYY-MM>.jsonl.gz

某个月的对象写入成功后，其对应的行会从 DB 删除，
因此热表里永远只保留留存窗口内的数据。可选的恢复
端点（``POST /audit/restore``）可按需重新导入某个月。

安全约定：

* 只有当某组的 *全部* 行都早于截止时间时才归档，因此
  仍在累积的当月永远不会被半途归档。
* 先上传再删除；上传失败时这些行会留在原处等
  下次运行（幂等 —— 重新归档某个月会覆盖对象，然后
  同一批行再被删除）。
* ``audit_logs`` 不在 ``AUDITED_TABLES`` 中，因此这些删除不会
  递归地产生审计行。
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import aioboto3
import structlog
from botocore.config import Config
from sqlalchemy import delete, func, select
from divine_db.models.audit import AuditLog

from divine_runner.settings import RunnerSettings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger(__name__)


def _archive_key(workspace_id: str, year_month: str) -> str:
    return f"audit/{workspace_id}/{year_month}.jsonl.gz"


def _row_to_dict(row: AuditLog) -> dict[str, object]:
    """把一行审计序列化为 JSON 安全的 dict（恢复时可完整往返）。"""
    return {
        "id": row.id,
        "workspace_id": row.workspace_id,
        "user_id": str(row.user_id) if row.user_id is not None else None,
        "action": row.action,
        "resource_type": row.resource_type,
        "resource_id": row.resource_id,
        "metadata": row.metadata_json,
        "ip_address": row.ip_address,
        "user_agent": row.user_agent,
        "created_at": row.created_at.isoformat(),
    }


async def rotate_audit_logs(ctx: dict[str, object]) -> dict[str, object]:
    """归档并清理早于留存窗口的审计行。cron 入口。"""
    factory = ctx.get("session_factory")
    settings = ctx.get("settings")
    if not callable(factory) or not isinstance(settings, RunnerSettings):
        return {"archived_months": 0, "error": "RUNNER_CTX_INVALID"}

    cutoff = datetime.now(UTC) - timedelta(days=settings.audit_log_retention_days)
    archived = 0
    rows_total = 0

    s3_session = aioboto3.Session()
    s3_config = Config(
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
        signature_version="s3v4",
    )

    async with (
        factory() as session,
        s3_session.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
            config=s3_config,
        ) as client,
    ):
        # 按 (workspace, YYYY-MM) 对过期行分组。``to_char`` 让
        # 分组在 Postgres 里完成，我们无需为了分桶而把行取回来。
        month_expr = func.to_char(AuditLog.created_at, "YYYY-MM")
        groups = (
            await session.execute(
                select(AuditLog.workspace_id, month_expr)
                .where(AuditLog.created_at < cutoff)
                .group_by(AuditLog.workspace_id, month_expr)
            )
        ).all()

        for workspace_id, year_month in groups:
            rows = (
                (
                    await session.execute(
                        select(AuditLog)
                        .where(
                            AuditLog.workspace_id == workspace_id,
                            func.to_char(AuditLog.created_at, "YYYY-MM") == year_month,
                            AuditLog.created_at < cutoff,
                        )
                        .order_by(AuditLog.created_at)
                    )
                )
                .scalars()
                .all()
            )
            if not rows:
                continue

            body = _serialise(rows)
            await client.put_object(
                Bucket=settings.s3_archive_bucket,
                Key=_archive_key(workspace_id, year_month),
                Body=body,
                ContentType="application/gzip",
            )
            ids = [r.id for r in rows]
            await session.execute(delete(AuditLog).where(AuditLog.id.in_(ids)))
            await session.commit()
            archived += 1
            rows_total += len(ids)
            log.info(
                "audit.rotate.archived",
                workspace_id=workspace_id,
                month=year_month,
                rows=len(ids),
            )

    log.info("audit.rotate.done", archived_months=archived, rows=rows_total)
    return {"archived_months": archived, "rows": rows_total}


def _serialise(rows: list[AuditLog]) -> bytes:
    """JSONL → 某个月审计行的 gzip 字节。"""
    lines = "\n".join(json.dumps(_row_to_dict(r), separators=(",", ":")) for r in rows)
    return gzip.compress(lines.encode("utf-8"))


async def restore_audit_logs(
    ctx: dict[str, object],
    workspace_id: str,
    year_month: str,
) -> dict[str, object]:
    """ARQ 任务：重新导入某个已归档的审计月。由 ``POST /audit/restore`` 入队。"""
    factory = ctx.get("session_factory")
    settings = ctx.get("settings")
    if not callable(factory) or not isinstance(settings, RunnerSettings):
        return {"restored": 0, "error": "RUNNER_CTX_INVALID"}
    async with factory() as session:
        restored = await restore_audit_month(
            session, workspace_id=workspace_id, year_month=year_month, settings=settings
        )
    return {"restored": restored, "workspace_id": workspace_id, "month": year_month}


async def restore_audit_month(
    session: AsyncSession,
    *,
    workspace_id: str,
    year_month: str,
    settings: RunnerSettings,
) -> int:
    """把归档的某个月重新导入热表。返回恢复的行数。

    由 API 的 ``POST /audit/restore`` 端点使用。幂等：已存在
    （id 相同）的行通过 ``ON CONFLICT DO NOTHING`` 跳过。
    """
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    s3_session = aioboto3.Session()
    s3_config = Config(
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
        signature_version="s3v4",
    )
    async with s3_session.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
        config=s3_config,
    ) as client:
        obj = await client.get_object(
            Bucket=settings.s3_archive_bucket,
            Key=_archive_key(workspace_id, year_month),
        )
        raw = await obj["Body"].read()

    decoded = gzip.decompress(raw).decode("utf-8")
    restored = 0
    for line in decoded.splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        stmt = (
            pg_insert(AuditLog)
            .values(
                id=record["id"],
                workspace_id=record["workspace_id"],
                user_id=record["user_id"],
                action=record["action"],
                resource_type=record["resource_type"],
                resource_id=record["resource_id"],
                metadata_json=record["metadata"],
                ip_address=record["ip_address"],
                user_agent=record["user_agent"],
                created_at=record["created_at"],
            )
            .on_conflict_do_nothing(index_elements=["id"])
        )
        await session.execute(stmt)
        restored += 1
    await session.commit()
    return restored
