---
title: 使用 Docker Compose 安装
description: 用 Docker Compose 自托管完整的 Divine 平台，包括数据库、存储、API、Web UI 和执行器。
---


以下步骤从当前仓库构建 API、Web 和执行器。先安装 Git、Node.js 20+ 和 Docker Compose v2 或更高版本。Windows 上使用 Docker Desktop 的 Linux 容器模式。首次构建需要联网下载基础镜像和依赖。

## 1. 创建私有配置

```bash
git clone https://github.com/kline6/ai-raunjianceshi.git
cd ai-raunjianceshi
node scripts/init-local-env.mjs
```

脚本只创建根目录下的 `.env`，不会覆盖已有配置。首次启动前可以修改管理员邮箱。妥善备份加密密钥，丢失后原有加密数据可能无法解密。不要把配置文件、数据库备份或包含密钥的日志上传到仓库。

| 配置 | 用途 |
| --- | --- |
| `DIVINE_SUPERADMIN_EMAIL`、`DIVINE_SUPERADMIN_PASSWORD` | 仅在空用户表中创建首个管理员 |
| `DIVINE_AUTH_SECRET`、`DIVINE_ENCRYPTION_KEY` | 分别用于认证与数据加密，后者是 32 字节随机值的 URL 安全 Base64 编码 |
| `POSTGRES_PASSWORD`、`DIVINE_S3_ACCESS_KEY`、`DIVINE_S3_SECRET_KEY` | 数据库和对象存储的独立凭据 |
| `DIVINE_S3_BUCKET` | 服务和初始化任务共用的存储桶名称 |

## 2. 构建与启动

在仓库根目录依次运行。配置检查成功后再启动。

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml --profile zero config --quiet
docker compose --env-file .env -f infra/docker/docker-compose.yml --profile zero up -d --build
docker compose --env-file .env -f infra/docker/docker-compose.yml --profile zero ps -a
```

首次启动时，`migrate` 和 `minio-init` 是一次性任务，正常结束的退出码为 0。检查 [API 健康状态](http://localhost:4000/health) 和 [Web 健康状态](http://localhost:3000/healthz)，再打开 [控制台](http://localhost:3000)。

## 3. 排查与停机

```bash
docker compose --env-file .env -f infra/docker/docker-compose.yml --profile zero logs --tail 80 migrate api web runner
docker compose --env-file .env -f infra/docker/docker-compose.yml --profile zero down
```

如果启动时报端口冲突，检查 3000、4000、5432、6379、9000 和 9001。停止时保留命名卷，避免给 down 添加删除卷的参数。更新前备份 PostgreSQL、对象存储与原始配置。详见[排障指南](https://github.com/kline6/ai-raunjianceshi/blob/main/docs/TROUBLESHOOTING.md)。

## 4. 可选模型与远程访问

基础功能无需模型。使用 Google 或 Antigravity 模型授权时，在本地配置对应的 `DIVINE_LLM_GOOGLE_OAUTH_CLIENT_ID`、`DIVINE_LLM_GOOGLE_OAUTH_CLIENT_SECRET` 或 `DIVINE_LLM_ANTIGRAVITY_OAUTH_CLIENT_ID`、`DIVINE_LLM_ANTIGRAVITY_OAUTH_CLIENT_SECRET`，重新运行启动命令。它们与网站登录的 Google 配置分开。

[Compose 配置](https://github.com/kline6/ai-raunjianceshi/blob/main/infra/docker/docker-compose.yml)默认绑定本机。远程部署请通过反向代理仅公开 Web 和 API，启用 HTTPS，修改 `DIVINE_WEB_URL` 和 `DIVINE_API_URL` 后重新构建前端。不要将数据库、Redis 和存储管理端口直接暴露到公网。集群部署另见 [Helm 配置](https://github.com/kline6/ai-raunjianceshi/tree/main/infra/helm/divine/)。
