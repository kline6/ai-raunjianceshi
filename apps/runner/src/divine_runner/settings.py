"""ARQ worker 的进程级设置，全部来自环境变量。

worker 与 :mod:`divine_api` 共用 ``DIVINE_DATABASE_URL``（整个平台一套
DB 配置），并与 :mod:`divine_mcp.pool` 共用 ``DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE``
（连接池通过 :func:`divine_mcp.pool._resolve_workspace_cap` 直接从环境变量读取 ——
我们在这里也暴露它，好让 worker 在启动时打印解析后的值，
也便于测试断言接线）。

其余旋钮一律使用 ``DIVINE_RUNNER_`` 前缀，即使两个进程从同一个 .env
文件启动，也不会与 API 的设置冲突。
"""

from __future__ import annotations

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RunnerSettings(BaseSettings):
    """ARQ worker 进程的顶层配置。"""

    model_config = SettingsConfigDict(
        env_prefix="DIVINE_RUNNER_",
        env_file=None,
        extra="ignore",
        case_sensitive=False,
        # 允许在环境变量别名之外，也用字段名构造（测试用）。
        populate_by_name=True,
    )

    # Redis：``DIVINE_RUNNER_REDIS_URL`` 会回退到 ``DIVINE_REDIS_URL``，
    # 使 API + worker 在并排部署时可以只用一个环境变量
    # 共享同一个 Redis URL。
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        validation_alias=AliasChoices("DIVINE_RUNNER_REDIS_URL", "DIVINE_REDIS_URL"),
    )

    # 数据库：与 apps/api 共用。读取无前缀的 DIVINE_DATABASE_URL，
    # 使同一个 .env 能保持两个进程一致。
    database_url: str = Field(
        default="postgresql+asyncpg://divine:divine@localhost:5432/divine",
        validation_alias=AliasChoices("DIVINE_RUNNER_DATABASE_URL", "DIVINE_DATABASE_URL"),
    )

    # 并发度：每个 worker 进程上 ARQ 并行运行的任务数。
    # ``DIVINE_RUNNER_CONCURRENCY`` 是标准旋钮（Task 21）。遗留的
    # ``DIVINE_RUNNER_MAX_JOBS_CONCURRENT`` 环境变量名仍是有效别名，
    # 已有部署升级时不会断。
    max_jobs_concurrent: int = Field(
        default=4,
        ge=1,
        validation_alias=AliasChoices(
            "DIVINE_RUNNER_CONCURRENCY",
            "DIVINE_RUNNER_MAX_JOBS_CONCURRENT",
        ),
    )

    # 单任务的 ARQ 重试预算。ARQ 最多把协程重新入队这么多次，
    # 之后任务被标记为失败。
    max_retries: int = Field(default=2, ge=0)

    # 单任务墙钟上限。预算耗尽时 ARQ 会杀掉该协程。
    # 默认值提高到 1800s（30 分钟）以支持端到端测试集；单步超时
    # 由 MCP 服务商层（``call_timeout_seconds``）强制执行。
    job_timeout_seconds: int = Field(default=1800, ge=1)

    # 工作区级 MCP 会话上限。从 DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE 读取，
    # 使 worker 与 divine_mcp.pool 看到同一个值，无需第二个环境变量。
    mcp_max_sessions_per_workspace: int = Field(
        default=16,
        ge=1,
        validation_alias=AliasChoices(
            "DIVINE_RUNNER_MCP_MAX_SESSIONS_PER_WORKSPACE",
            "DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE",
        ),
    )

    # MCP 连接池排队预算：acquire() 等待空闲槽位的最长时间。
    # 读取无前缀的 ``DIVINE_MCP_QUEUE_TIMEOUT_SECONDS``，使执行器
    # 与上限层共享同一个事实来源（与上面的
    # ``mcp_max_sessions_per_workspace`` 别名一致）。
    mcp_queue_timeout_seconds: float = Field(
        default=30.0,
        gt=0.0,
        validation_alias=AliasChoices(
            "DIVINE_RUNNER_MCP_QUEUE_TIMEOUT_SECONDS",
            "DIVINE_MCP_QUEUE_TIMEOUT_SECONDS",
        ),
    )

    # ARQ 队列名 + 结果保留时长。
    queue_name: str = Field(default="divine:runs")
    keep_result_seconds: int = Field(default=3600, ge=0)

    # 证据录制模式。默认关闭，使常规 CI/测试执行保持
    # 全速。开启后，执行器会在步骤之间插入短暂停顿，
    # 使会话录像（由 playwright-mcp 的 Node 子进程录制）足够长，
    # 能跟得上逐步骤节拍，下游证据（每步的
    # 截图 + 时间戳）读起来才像一条正常时间线。读取无前缀的
    # ``DIVINE_EVIDENCE_RECORDING``，使生命周期 CLI 与 worker 保持一致。
    evidence_recording: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "DIVINE_RUNNER_EVIDENCE_RECORDING",
            "DIVINE_EVIDENCE_RECORDING",
        ),
    )
    # 证据录制开启时，在每个步骤之后插入的停顿（毫秒）。
    # 仅在证据模式下生效 —— 绝不影响默认执行。
    evidence_pause_ms: int = Field(
        default=700,
        ge=0,
        validation_alias=AliasChoices(
            "DIVINE_RUNNER_EVIDENCE_PAUSE_MS",
            "DIVINE_EVIDENCE_PAUSE_MS",
        ),
    )

    # 产物存储后端："s3"（默认，服务端模式）或 "local"（磁盘
    # 目录，无 MinIO/S3 的本地模式）。读取无前缀的变体，
    # 使 API + worker 共用一个 .env。
    artifacts_backend: str = Field(
        default="s3",
        validation_alias=AliasChoices(
            "DIVINE_RUNNER_ARTIFACTS_BACKEND", "DIVINE_ARTIFACTS_BACKEND"
        ),
    )
    artifacts_dir: str = Field(
        default=".divine/artifacts",
        validation_alias=AliasChoices("DIVINE_RUNNER_ARTIFACTS_DIR", "DIVINE_ARTIFACTS_DIR"),
    )

    # 产物上传的 S3 / MinIO 目标。默认值指向本地 MinIO
    # （docker-compose 开发栈）。生产部署会覆盖 endpoint、
    # 换成真实 bucket URL。凭证默认用众所周知的 MinIO
    # 开发默认值 —— 生产环境必须通过环境变量覆盖。
    s3_endpoint: str = Field(
        default="http://localhost:9000",
        validation_alias=AliasChoices("DIVINE_RUNNER_S3_ENDPOINT", "DIVINE_S3_ENDPOINT"),
    )
    s3_bucket: str = Field(
        default="divine-artifacts",
        validation_alias=AliasChoices("DIVINE_RUNNER_S3_BUCKET", "DIVINE_S3_BUCKET"),
    )
    s3_access_key: str = Field(
        default="minioadmin",
        validation_alias=AliasChoices("DIVINE_RUNNER_S3_ACCESS_KEY", "DIVINE_S3_ACCESS_KEY"),
    )
    s3_secret_key: str = Field(
        default="minioadmin",
        validation_alias=AliasChoices("DIVINE_RUNNER_S3_SECRET_KEY", "DIVINE_S3_SECRET_KEY"),
    )
    s3_region: str = Field(
        default="us-east-1",
        validation_alias=AliasChoices("DIVINE_RUNNER_S3_REGION", "DIVINE_S3_REGION"),
    )

    # M4-32 / M4-29：归档审计日志与工作区
    # 导出 tar 包所用的冷存储 bucket。它与产物 bucket 分开，便于让保留期 /
    # 生命周期策略各不相同（归档存得更久、层级更便宜）。
    s3_archive_bucket: str = Field(
        default="divine-archive",
        validation_alias=AliasChoices(
            "DIVINE_RUNNER_S3_ARCHIVE_BUCKET", "DIVINE_S3_ARCHIVE_BUCKET"
        ),
    )

    # M4-32：audit_logs 的热表保留天数。超过该时长的行会被搬
    # 到冷存储（按工作区、按月压缩成 JSONL），由每日的
    # ``rotate_audit_logs`` 定时任务完成，并从数据库中删除。
    audit_log_retention_days: int = Field(
        default=365,
        ge=1,
        validation_alias=AliasChoices(
            "DIVINE_RUNNER_AUDIT_LOG_RETENTION_DAYS",
            "DIVINE_AUDIT_LOG_RETENTION_DAYS",
        ),
    )


def get_settings() -> RunnerSettings:
    """返回一个新的 RunnerSettings 实例（从环境变量解析）。"""
    return RunnerSettings()
