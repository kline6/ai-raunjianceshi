---
title: 生产环境自托管
description: 用 Docker Compose 运行 Divine 全套服务。必需的服务、环境变量、产物存储、备份与升级。
---

Divine 以一个 compose 文件背后的一小组容器形式自托管：
`infra/docker/docker-compose.yml`。本指南讲的是把它真正跑起来——在
VPS 或内部主机上——而不是[快速开始](/docs/guides/getting-started/)里那条一条命令的本地启动。
Kubernetes 场景参见 [Helm 安装](/docs/install/kubernetes/)。

:::caution
Divine 仍处于 v1.0 之前（Apache-2.0）。次要版本之间会有破坏性变更：
每次升级前先阅读更新日志，并保持备份是最新的。
:::

## 必需的服务

| 服务 | 镜像 | 作用 |
|---------|-------|------|
| `postgres` | `pgvector/pgvector:pg16` | 主数据库（带 pgvector 扩展的 Postgres 16） |
| `redis` | `redis:7-alpine` | 执行队列与缓存，启用了仅追加持久化 |
| `minio` + `minio-init` | `cgr.dev/chainguard/minio:latest-dev` + `cgr.dev/chainguard/minio-client:latest-dev` | S3 兼容的产物存储；init 任务负责创建存储桶 |
| `migrate` | `ghcr.io/kline/divine-api`（预构建） | 一次性的 `alembic upgrade head`，在 API 启动前运行 |
| `api` | `ghcr.io/kline/divine-api`（预构建） | 端口 4000 上的 REST API，健康检查位于 `/health` |
| `runner` | `ghcr.io/kline/divine-runner`（预构建） | 从队列执行测试执行任务 |
| `web` | `ghcr.io/kline/divine-web`（预构建） | Web UI，在端口 3000 上提供服务 |

应用镜像按每个 `v*` 发布版分发；用
`DIVINE_IMAGE_TAG=<version>` 锁定某个版本，或用
`docker compose ... up -d --build` 从源码构建（每个服务也带有 `build:`
段）。

外部 Postgres、Redis 或 S3 端点同样可用：把
`DIVINE_DATABASE_URL`、`DIVINE_REDIS_URL` 和 `DIVINE_S3_*` 变量指向
你托管的服务即可。外部 Postgres 必须提供 pgvector 扩展
（`CREATE EXTENSION IF NOT EXISTS vector;`）。

## 启动整套服务

```bash
git clone https://github.com/kline6/ai-raunjianceshi
cd ai-raunjianceshi
cp .env.example .env
# edit .env before starting (see below)
make docker-up
```

先生成真正的密钥：

```bash
openssl rand -hex 32     # DIVINE_AUTH_SECRET
openssl rand -base64 32  # DIVINE_ENCRYPTION_KEY
```

`make docker-up-local` 还会额外启动 Ollama 并执行一次性的模型拉取。
LLM 服务商在 Web UI 中按工作区配置和验证，而不是通过环境变量：参见
[自带 LLM](/docs/guides/llm-setup/)。

## 环境变量配置

所有变量都使用 `DIVINE_` 前缀（另外还有用于内置数据库的
`POSTGRES_PASSWORD`）。完整清单在
[环境变量参考](/docs/reference/environment/)中；以下这些是生产安装
必须配对的。

### 必需的密钥

| 变量 | 用途 |
|----------|---------|
| `POSTGRES_PASSWORD` | 内置 Postgres 的密码 |
| `DIVINE_AUTH_SECRET` | 会话与令牌签名密钥（32 字符随机值） |
| `DIVINE_ENCRYPTION_KEY` | 用于 AES 加密已存储 LLM 服务商密钥的 base64 32 字节密钥 |

### 基础设施

| 变量 | 默认值（compose） | 用途 |
|----------|-------------------|---------|
| `DIVINE_DATABASE_URL` | compose 内的 Postgres | `postgresql+asyncpg://...` 连接串 |
| `DIVINE_REDIS_URL` | `redis://redis:6379/0` | 队列与缓存 |
| `DIVINE_S3_ENDPOINT` | `http://minio:9000` | S3 兼容端点 |
| `DIVINE_S3_BUCKET` | `divine-artifacts` | 产物存储桶 |
| `DIVINE_S3_ACCESS_KEY` / `DIVINE_S3_SECRET_KEY` | `minioadmin` | 生产环境请修改 |
| `DIVINE_WEB_URL` / `DIVINE_API_URL` | `http://localhost:3000` / `http://localhost:4000` | 公开 URL，用于链接与 CORS |
| `DIVINE_COOKIE_SECURE` | `false` | 在 HTTPS 之后设为 `true`，使会话 cookie 仅通过 TLS 传输 |

### 执行器与 MCP 连接池调优

| 变量 | 默认值 | 用途 |
|----------|---------|---------|
| `DIVINE_RUNNER_CONCURRENCY` | `4` | 每个执行器 worker 进程的并行任务数 |
| `DIVINE_RUNNER_MAX_RETRIES` | `2` | 每个任务在瞬时故障时的重试预算 |
| `DIVINE_RUNNER_JOB_TIMEOUT_SECONDS` | `1800` | 每个执行任务的硬性墙钟时间预算 |
| `DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE` | `16` | 每个工作区并发 MCP 会话的上限 |
| `DIVINE_MCP_QUEUE_TIMEOUT_SECONDS` | `30` | 获取 MCP 连接时等待空闲槽位的时长 |

经验法则：当大多数执行都指向同一个工作区时，每个副本的
`DIVINE_RUNNER_CONCURRENCY` 乘以每次执行的平均步骤数，应当保持在
每工作区 MCP 会话上限之内。修改 `.env` 后需重启 `api` 与 `runner`。

## 鉴权模型

入驻在设计上是封闭的：

- **超级管理员引导。** 在 `.env` 中设置 `DIVINE_SUPERADMIN_EMAIL`、
  `DIVINE_SUPERADMIN_PASSWORD`，以及可选的
  `DIVINE_SUPERADMIN_WORKSPACE_NAME`。该账号会在 API 启动时幂等地创建，
  且仅当尚不存在任何用户时才会创建。首次登录后请修改
  密码。
- **此后仅限邀请。** 没有开放注册。已有成员从 Settings 发送
  邀请链接；邀请默认在 168 小时后过期
  （`DIVINE_INVITE_TTL_HOURS`）。
- **可选的 Google OAuth。** 设置 `DIVINE_OAUTH_GOOGLE_CLIENT_ID` 和
  `DIVINE_OAUTH_GOOGLE_CLIENT_SECRET` 即可启用；只有两者都存在时
  才会对外展示该选项。

## 产物存储

执行会产生截图、录像、trace 和报告。全部落在
S3 存储桶中，而 API 通过预签名 URL 提供下载，因此该存储桶
不需要在 compose init 任务所配置之外再公开可达。请据此规划存储容量：
录像证据占大头，而存储桶会随执行量增长。每次执行存储哪些内容，参见
[产物证据](/docs/concepts/evidence/)。

## 反向代理与 TLS

在整套服务前面终止 TLS，并转发到各容器。以
Caddy 为例，把 API、WebSocket 和 SSE 流量转发到 API（端口 4000），
其余全部转发到 web 容器（端口 3000）：

```text
divine.example.com {
  reverse_proxy /api/* localhost:4000
  reverse_proxy /ws/*  localhost:4000
  reverse_proxy /sse/* localhost:4000
  reverse_proxy        localhost:3000
}
```

启用 HTTPS 后记得设置 `DIVINE_COOKIE_SECURE=true`，并把
`DIVINE_WEB_URL` / `DIVINE_API_URL` 设为公开 URL。

## 备份

| 层级 | 策略 | 频率 |
|-------|----------|-----------|
| Postgres | `pg_dump --format=custom` 到异地对象存储 | 每 6 小时 |
| Postgres WAL | wal-g 或 pgbackrest 流式归档 | 持续 |
| MinIO 产物 | `mc mirror` 到远程存储桶 | 每 24 小时 |
| `DIVINE_ENCRYPTION_KEY` | 密封密钥或外部 KMS，存放在主机之外 | 每 90 天或更久轮换一次 |

:::caution
没有完全一致的 `DIVINE_ENCRYPTION_KEY`，恢复出来的 LLM 服务商
配置将无法读取。请把该密钥与数据库转储分开备份，
并且永远不要在运行中的系统上随意重新生成它。
:::

恢复演练（每季度做一次，而不是等灾难发生时才做）：

1. 准备一台新主机或命名空间。
2. 对最新的转储执行 `pg_restore --clean --if-exists`。
3. 把产物存储桶镜像回来。
4. 应用同一个 `DIVINE_ENCRYPTION_KEY`。
5. 部署与转储完全相同的 Divine 版本。
6. 冒烟测试：登录、打开一次旧执行、下载一个产物。

## 升级

1. 阅读更新日志中的破坏性变更（数据模型、变量改名）。
2. 锁版本时设置 `DIVINE_IMAGE_TAG`，然后运行 `make docker-up`
   拉取新镜像并重启。从源码构建时使用 `make docker-up-prod`。
3. `migrate` 服务会在 API 启动前执行 `alembic upgrade head`，
   因此 schema 迁移在启动时自动完成。
4. 校验 API 的 `/health` 并登录。

回滚方式是检出上一个版本并恢复与之匹配的
数据库备份；在 v1.0 之前，迁移不保证可安全降级。

## 故障排查

| 症状 | 可能原因 | 修复方式 |
|---------|--------------|-----|
| API 反复重启 | `DIVINE_ENCRYPTION_KEY` 长度不对 | 用 `openssl rand -base64 32` 重新生成 |
| 配置变更没有生效 | 改了 `.env` 但服务未重启 | `docker compose restart api runner` |
| 外部 Postgres 上迁移失败 | 缺少 pgvector 扩展 | 以超级用户执行 `CREATE EXTENSION IF NOT EXISTS vector;` |
| Ollama 调用超时 | Ollama 尚未拉取模型 | `docker compose exec ollama ollama pull <model>` |
| 代理后面的 WebSocket 断开 | 代理读超时太短 | 提高代理读超时（例如 3600s） |

更多内容见[故障排查](/docs/help/troubleshooting/)。这套配置的本地快捷
版本，参见 [Docker 安装](/docs/install/docker/)。
