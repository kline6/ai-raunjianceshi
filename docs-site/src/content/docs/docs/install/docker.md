---
title: 使用 Docker Compose 安装
description: 用 Docker Compose 自托管完整的 Divine 平台，包括数据库、存储、API、Web UI 和执行器。
---

Docker Compose 是把完整 Divine 平台自托管在单台机器上的推荐方式：
Web TCM、API、确定性执行器以及所有支撑服务。

## 你会得到什么

| 服务 | 镜像 | 端口 | 用途 |
|---------|-------|------|---------|
| `postgres` | `pgvector/pgvector:pg16` | 5432 | 主数据库 |
| `redis` | `redis:7-alpine` | 6379 | 执行队列（ARQ） |
| `minio` | `cgr.dev/chainguard/minio:latest-dev` | 9000, 9001 | 产物存储（截图、视频） |
| `api` | `ghcr.io/kline/divine-api` | 4000 | FastAPI 后端 |
| `web` | `ghcr.io/kline/divine-web` | 3000 | Web UI（nginx） |
| `runner` | `ghcr.io/kline/divine-runner` | 无 | ARQ worker，通过 MCP 分派步骤 |

应用镜像在每次 `v*` 发布时预构建并发布到 GHCR，因此常规安装是
**拉取**它们——不需要本地构建。从源码构建
（`infra/docker/Dockerfile.*`）在开发时依然可用。

一次性的 `migrate` 服务会在 API 启动前执行 `alembic upgrade head`，
`minio-init` 服务则负责创建产物存储桶。你不需要手工跑迁移。

## 环境要求

- 带 Compose 插件的 Docker
- 整套服务大约需要 4 GB 空闲内存

## 安装

克隆仓库并创建你的 env 文件：

```bash
git clone https://github.com/kline/divine && cd divine
cp .env.example .env
```

编辑 `.env`，设置必需的密钥以及一个超级管理员账号，以便登录：

```bash
POSTGRES_PASSWORD=<strong-password>
DIVINE_AUTH_SECRET=<random-hex>          # openssl rand -hex 32
DIVINE_ENCRYPTION_KEY=<random-base64>    # openssl rand -base64 32
DIVINE_SUPERADMIN_EMAIL=admin@example.com
DIVINE_SUPERADMIN_PASSWORD=<strong-password>
```

然后拉取预构建镜像并启动整套服务（compose 文件位于
`infra/docker/`，且每个服务都在 profile 之后，所以要同时传两个参数）：

```bash
make docker-up
```

仓库尚为私有期间，从 GHCR 执行 `docker pull` 需要先登录：
`docker login ghcr.io -u <github-user>`，使用的 token 需要带 `read:packages`。

用 `DIVINE_IMAGE_TAG` 锁定具体的镜像发布版本（默认 `latest`），
例如 `DIVINE_IMAGE_TAG=0.1.0`。若要改为从源码构建而不是拉取，使用
`make docker-up-prod`（会加上 `--build`）。

或者用快捷方式（拉取加启动）：

```bash
make docker-up
```

容器健康后打开 <http://localhost:3000>。

:::caution
如果超级管理员相关变量留空，compose 文件会回退到
开发默认值 `zhangmin@example-retail.local` / `admin123`。永远不要把它们
带到任何可从网络访问的环境：请在 `.env` 中设置你自己的值。
:::

## 首次登录与入驻

用 `.env` 中的超级管理员邮箱和密码登录。该账号会在 API 启动时
幂等地创建，但仅当尚不存在任何用户时才创建，因此不会破坏已有安装。

入驻默认仅限邀请：在 **Settings** 中为团队其他成员生成邀请链接。
没有开放注册页面。

登录后即可使用手工 TCM。在使用 MCP 或开始一次执行之前，打开
**Settings，然后 LLM**，保存一个服务商，并执行 **Test connection**。

## 关键 .env 变量

| 变量 | 默认值 | 何时需要修改 |
|----------|---------|----------------|
| `POSTGRES_PASSWORD` | `divine` | 首次启动前，总是修改 |
| `DIVINE_AUTH_SECRET` | placeholder | 总是：`openssl rand -hex 32` |
| `DIVINE_ENCRYPTION_KEY` | placeholder | 总是：`openssl rand -base64 32`。用于静态加密工作区 LLM 密钥；丢失将导致已存储的 LLM 配置无法读取 |
| `DIVINE_SUPERADMIN_EMAIL` / `DIVINE_SUPERADMIN_PASSWORD` | 空 | 总是设置，否则无法登录 |
| `DIVINE_SUPERADMIN_WORKSPACE_NAME` | `Default Workspace` | 可选：首个工作区的名称 |
| `DIVINE_WEB_URL` / `DIVINE_API_URL` | `http://localhost:3000` / `http://localhost:4000` | 部署在真实域名下时 |
| `DIVINE_S3_ACCESS_KEY` / `DIVINE_S3_SECRET_KEY` | `minioadmin` / `minioadmin` | 任何非本地部署 |
| `DIVINE_S3_BUCKET` | `divine-artifacts` | 指向已有的存储桶时 |
| `DIVINE_COOKIE_SECURE` | `false` | 生产环境处于 HTTPS 之后时设为 `true` |
| `DIVINE_RUNNER_CONCURRENCY` | `4` | 每个执行器进程的并行任务数 |
| `DIVINE_RUNNER_JOB_TIMEOUT_SECONDS` | `1800` | 较长的 E2E 测试集需要更大值 |

:::note
LLM 不通过环境变量配置。服务商在 Web UI 中按工作区设置
（**Settings，然后 LLM**），密钥以 AES-GCM 加密后静态存储。参见
[LLM 就绪状态](/docs/reference/llm-readiness/)。
:::

## 可选的内置模型

`make docker-up-local` 会启动平台加 Ollama，并拉取一个小型
instruct 模型（默认 `qwen2.5:0.5b`；可用
`DIVINE_LOCAL_SMOKE_MODEL` 覆盖）。在工作区 Settings 中配置 Ollama URL，
并在执行测试前校验连接。

## 试用演示

```bash
make demo
```

这会启动整套服务以及 **Brewly**——一个小型咖啡店示例应用——并
基于它的 PRD 生成的测试集填充数据：

- Web UI：<http://localhost:3000>，用 `2213858962@qq.com` / `demo1234` 登录
- Brewly：<http://localhost:8089>

打开 **Settings，然后 LLM** 并校验一个服务商。然后打开 **Test Cases**，
选择 "Brewly" 测试集，点击 **Run**，观察 API 步骤和浏览器步骤针对
正在运行的应用执行，并带截图。

## 填充数据

用于非演示用途的开发数据（项目、测试集、测试用例）：

```bash
make seed
# or, inside the api container:
docker compose -f infra/docker/docker-compose.yml exec api python -m divine_db.seed
```

填充会创建三个账号（`zhangmin@`、`zhaolei@`、`sunhao@example-retail.local`），
共用密码 `admin123`。它们仅用于本地开发。

## 日常运维

```bash
make docker-logs        # tail all services
make docker-logs-api    # tail the API only
make docker-ps          # container status
make docker-down        # stop everything, keep data
make docker-clean       # stop and DELETE volumes (destroys data)
```

要让代码改动生效，请重新构建：

```bash
make docker-up-prod
```

## 接入你的 IDE

平台已在运行后，把 MCP 服务器接上去，这样 IDE 生成的测试用例、
执行和产物证据都会发布到 Web TCM：

```bash
npx -y @kline/divine-mcp init \
  --api-url http://localhost:4000 --api-key sk_divine_xxx
```

细节与 API key 的创建方式参见[安装 MCP 服务器](/docs/install/mcp-server/)。

## 下一步

- [快速开始](/docs/guides/getting-started/)：10 分钟上手路径
- [自托管指南](/docs/guides/self-hosting/)：TLS、备份与加固
- [Kubernetes 安装](/docs/install/kubernetes/)：Helm chart
- [环境变量参考](/docs/reference/environment/)：全部变量
