---
title: 环境变量
description: 全部 DIVINE_* 环境变量，按组件划分——API、执行器、MCP 服务器与 CLI——含用途与默认值。
---

所有 Divine 环境变量都使用 `DIVINE_` 前缀。API 与执行器可以共用一份
`.env` 文件：执行器专属的开关使用 `DIVINE_RUNNER_` 前缀，并在两个进程
应当保持一致的地方回退到无前缀变量（见下文标注）。

:::note
**LLM 服务商不通过环境变量配置。** 服务商与 API key 在 Web UI 中按工作区
设置（Settings、LLM）并以 AES-GCM 加密存储。测试中出现的 `DIVINE_LLM_*`
变量会被平台忽略。参见 [LLM 配置](/docs/guides/llm-setup/)。
:::

## API 服务器

| 变量 | 用途 | 默认值 |
|---|---|---|
| `DIVINE_DATABASE_URL` | Postgres 连接 URL（asyncpg） | `postgresql+asyncpg://divine:divine@localhost:5432/divine` |
| `DIVINE_REDIS_URL` | Redis URL（队列 + pubsub） | `redis://localhost:6379/0` |
| `DIVINE_AUTH_SECRET` | 会话/JWT 签名密钥（32 字符随机 hex）。必需。 | 无 |
| `DIVINE_ENCRYPTION_KEY` | 用于对已存储密钥（LLM key、集成令牌）做 AES-GCM 加密的 32 字节 base64 密钥。必需。 | 无 |
| `DIVINE_S3_ENDPOINT` | 对象存储端点（MinIO/S3） | `http://minio:9000`（compose） |
| `DIVINE_S3_BUCKET` | 产物存储桶 | `divine-artifacts` |
| `DIVINE_S3_ACCESS_KEY` | 对象存储 access key | `minioadmin` |
| `DIVINE_S3_SECRET_KEY` | 对象存储 secret key | `minioadmin` |
| `DIVINE_S3_REGION` | 对象存储区域 | `us-east-1` |
| `DIVINE_S3_ARCHIVE_BUCKET` | 用于归档审计日志与工作区导出的冷存储桶 | `divine-archive` |
| `DIVINE_ARTIFACTS_BACKEND` | 产物存储后端：`s3` 或 `local`（普通磁盘目录） | `s3` |
| `DIVINE_ARTIFACTS_DIR` | 后端为 `local` 时的产物目录 | `.divine/artifacts` |
| `DIVINE_SUPERADMIN_EMAIL` | 超级管理员引导邮箱，在不存在任何用户时于首次启动幂等创建 | 空（跳过引导） |
| `DIVINE_SUPERADMIN_PASSWORD` | 超级管理员引导密码 | 空 |
| `DIVINE_SUPERADMIN_WORKSPACE_NAME` | 引导工作区的名称 | `Default Workspace` |
| `DIVINE_OAUTH_GOOGLE_CLIENT_ID` | 可选的 Google OAuth client id | 空 |
| `DIVINE_OAUTH_GOOGLE_CLIENT_SECRET` | 可选的 Google OAuth client secret | 空 |
| `DIVINE_COOKIE_SECURE` | 在 HTTPS 之后设为 `true`，使会话 cookie 仅走 TLS | `false` |
| `DIVINE_WEB_URL` | Web UI 的公开 URL（用于通知与 PR 评论中的链接） | `http://localhost:3000` |
| `DIVINE_API_URL` | API 的公开 URL | `http://localhost:4000` |
| `DIVINE_EMBEDDINGS` | 用于语义用例搜索的本地 embedding 后端（例如 `fastembed`）；未设置则降级为词法搜索 | 未设置 |
| `DIVINE_EMBEDDINGS_BACKEND` | embedding 后端选择器 | 未设置 |
| `DIVINE_EMBEDDINGS_MODEL` | embedding 模型名称（例如 `BAAI/bge-small-en-v1.5`） | 后端默认 |
| `DIVINE_AUDIT_LOG_RETENTION_DAYS` | 审计日志行在热表中保留、之后轮转到冷存储的天数 | `365` |
| `DIVINE_EVAL_FIXTURES_DIR` | eval 执行的 fixture 目录 | `eval/fixtures` |

Docker Compose 服务栈还会为内置 Postgres 服务使用 `POSTGRES_PASSWORD`。

## 执行器（ARQ worker）

执行器的开关优先读取 `DIVINE_RUNNER_*`；在标注处会回退到无前缀变量，
使两个进程能靠同一份 `.env` 保持同步。

| 变量 | 用途 | 默认值 |
|---|---|---|
| `DIVINE_RUNNER_DATABASE_URL`（回退到 `DIVINE_DATABASE_URL`） | worker 使用的 Postgres URL | 与 API 相同 |
| `DIVINE_RUNNER_REDIS_URL`（回退到 `DIVINE_REDIS_URL`） | ARQ 队列使用的 Redis URL | `redis://localhost:6379/0` |
| `DIVINE_RUNNER_CONCURRENCY`（旧别名 `DIVINE_RUNNER_MAX_JOBS_CONCURRENT`） | 每个 worker 进程并行执行的任务数 | `4` |
| `DIVINE_RUNNER_MAX_RETRIES` | 每个任务在瞬时故障时的重试预算 | `2` |
| `DIVINE_RUNNER_JOB_TIMEOUT_SECONDS` | 单个 `run_test_case` 任务的硬性墙钟预算 | `1800` |
| `DIVINE_RUNNER_QUEUE_NAME` | ARQ 队列名 | `divine:runs` |
| `DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE`（或 `DIVINE_RUNNER_MCP_MAX_SESSIONS_PER_WORKSPACE`） | 跨所有服务商的每工作区并发 MCP 会话上限 | `16` |
| `DIVINE_MCP_QUEUE_TIMEOUT_SECONDS`（或 `DIVINE_RUNNER_MCP_QUEUE_TIMEOUT_SECONDS`） | 一次 MCP 获取在报 `MCP_POOL_EXHAUSTED` 之前等待空闲槽位的最长时间 | `30` |
| `DIVINE_RUNNER_S3_ENDPOINT`（回退到 `DIVINE_S3_ENDPOINT`） | 用于产物上传的对象存储端点 | `http://localhost:9000` |
| `DIVINE_RUNNER_S3_BUCKET`（回退到 `DIVINE_S3_BUCKET`） | 产物存储桶 | `divine-artifacts` |
| `DIVINE_RUNNER_S3_ACCESS_KEY`（回退到 `DIVINE_S3_ACCESS_KEY`） | access key | `minioadmin` |
| `DIVINE_RUNNER_S3_SECRET_KEY`（回退到 `DIVINE_S3_SECRET_KEY`） | secret key | `minioadmin` |
| `DIVINE_RUNNER_S3_REGION`（回退到 `DIVINE_S3_REGION`） | 区域 | `us-east-1` |
| `DIVINE_RUNNER_S3_ARCHIVE_BUCKET`（回退到 `DIVINE_S3_ARCHIVE_BUCKET`） | 冷存储桶 | `divine-archive` |
| `DIVINE_RUNNER_ARTIFACTS_BACKEND`（回退到 `DIVINE_ARTIFACTS_BACKEND`） | `s3` 或 `local` | `s3` |
| `DIVINE_RUNNER_ARTIFACTS_DIR`（回退到 `DIVINE_ARTIFACTS_DIR`） | 本地产物目录 | `.divine/artifacts` |
| `DIVINE_EVIDENCE_RECORDING`（或 `DIVINE_RUNNER_EVIDENCE_RECORDING`） | 产物证据模式：在步骤之间插入短暂停顿，使会话录像与逐步截图读起来像一条时间线 | `false` |
| `DIVINE_EVIDENCE_PAUSE_MS`（或 `DIVINE_RUNNER_EVIDENCE_PAUSE_MS`） | 产物证据模式下每个步骤之后的停顿时长（ms） | `700` |
| `DIVINE_RUNNER_AUDIT_LOG_RETENTION_DAYS`（回退到 `DIVINE_AUDIT_LOG_RETENTION_DAYS`） | 轮转定时任务使用的审计日志热保留天数 | `365` |
| `DIVINE_OTEL_DISABLED` | `true` / `1` / `yes` 会跳过 OpenTelemetry tracer 初始化 | 未设置 |

生产环境必须覆盖 MinIO 的开发凭据。参见[自托管](/docs/guides/self-hosting/)。

## MCP 服务器与生命周期

这些变量设置在 IDE 的 MCP 配置（`.mcp.json` 或等价文件）的 `env` 块中，
或在 CLI 运行的 shell 中。

| 变量 | 用途 | 默认值 |
|---|---|---|
| `DIVINE_API_URL` | Divine 服务器 URL。在 MCP 服务器启动时与 API key 一并必需（通过 `GET /api/v1/api-keys/whoami` 校验）；否则服务器拒绝启动。 | 无 |
| `DIVINE_API_KEY` | 固定每个工具发布到哪个工作区/项目的 API key | 无 |
| `DIVINE_PYTHON` | npx 启动器应使用的 Python >= 3.11 解释器路径 | `PATH` 上第一个合适的 `python` |
| `DIVINE_CONFIG_DIR` | 保存启动器凭据（`credentials.json`）的目录 | `~/.config/divine` |
| `DIVINE_RECREATE_PROJECT` | `1` / `true` 的行为等同 `publish.recreateProject`：显式选择加入重建过期的项目绑定 | 未设置 |
| `DIVINE_EVIDENCE_SLOWMO_MS` | 产物证据模式下注入生成的前端测试的慢动作延时（ms） | `300` |

## 平台 CLI

| 变量 | 用途 | 默认值 |
|---|---|---|
| `DIVINE_API_URL` | API base URL（可被 `--api-url` 覆盖） | `http://localhost:4000` |
| `DIVINE_TOKEN` | bearer 令牌（可被 `--token` 覆盖） | 无 |
| `DIVINE_WORKSPACE_ID` | 作为 `X-Workspace-Id` 发送的工作区 id（可被 `--workspace` 覆盖） | 无 |

这些变量所支撑的参数，参见 [CLI 参考](/docs/reference/cli/)。

:::tip
最小生产清单：`DIVINE_AUTH_SECRET`、`DIVINE_ENCRYPTION_KEY`、`DIVINE_DATABASE_URL`、
`DIVINE_REDIS_URL`、带真实凭据的 `DIVINE_S3_*` 一整套、`DIVINE_COOKIE_SECURE=true`，
以及用于首次登录的超级管理员两项。
:::
