# docs/DEPLOYMENT.md

> 如何以 3 种模式部署 Divine OSS：单主机 docker-compose、独立的一体化容器，以及用于 k8s 生产的 Helm chart。架构背景请读 [ARCHITECTURE.md](./ARCHITECTURE.md)。LLM 就绪状态请读 [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)。
>
> Divine Cloud 指未来由 Divine 托管的协作部署，目前
> **即将推出**。它不是模型服务商层级。下文出现的旧层级引用
> 均为历史内容，不得用作部署配置。
>
> ℹ️ **当前已构建：** §1.1 快速开始、compose 栈（`infra/docker/docker-compose.yml` —— 权威文件；web 在 **3000**，API 在 **4000**，镜像 tag 由 `DIVINE_IMAGE_TAG` 固定）、一体化镜像 `ghcr.io/kline/divine`，以及仓库内的 chart `infra/helm/divine`（无迁移 hook —— 见 docs-site 的 Kubernetes 指南）。下文带注释的 YAML/env 摘录，以及 OCI-chart/HPA 各节，属于 M3–M4 的**目标规范**，并有多处与实际发布的文件不一致（端口号、`DIVINE_VERSION`、`DIVINE_LLM_*`）。注意：实际发布的平台**没有 `DIVINE_LLM_*` 环境变量** —— LLM 是在 web UI 中按工作区配置的。
>
> 最快的本地安装方式根本不是 compose：`npx @kline/divine onboard` 一条命令即可在 SQLite 上启动整个平台（见 `packages/divine-npx/README.md`）。

---

## 0. 选择模式

| 模式 | 适用对象 | 投入 | 规模 | 离线/隔离网络 |
|------|----------|--------|-------|------------|
| **Compose** | 自托管 VPS、家庭实验室、小团队（<50 用户） | 5 分钟 | 1 台主机，纵向扩展 | 支持 |
| **Standalone** | 演示 / 个人爱好 /「一条命令试一下」 | 1 分钟 | 1 个容器，≤10 用户 | 支持 |
| **Helm (k8s)** | 生产、多租户、多区域 | 30 分钟 | 横向自动伸缩 | 支持 |

所有模式的默认层级 = **ZERO**（无 LLM 也能运行）。要升级到 LOCAL/CLOUD，请在 web UI 中按工作区配置 LLM 服务商（Settings → LLM）—— 而不是通过环境变量。[§5 层级矩阵](#5-tier-specific-environment-matrix)描述的是旧的基于环境变量的开关（仅规范）。

**UAT 文档导出**（`POST /api/v1/projects/{id}/exports/uat`）在**每一种**模式下都可用，且不需要额外的系统包：PDF 引擎是 `fpdf2`（纯 Python），因此在 Docker 镜像（S3/`s3://` 证据）与 npx 本地包（SQLite、`local://` 证据）中行为一致。无需 pango/cairo/原生库。

---

## 1. 模式 1 —— 单主机 docker-compose

### 1.1 5 分钟快速开始

```bash
git clone https://github.com/kline/divine.git
cd divine
cp .env.example .env                        # default ZERO tier; set secrets + superadmin
make docker-up                              # pulls prebuilt ghcr.io/kline/divine-* images + boots
open http://localhost:3000
```

迁移会自动运行（一次性的 `migrate` 服务）。应用镜像按 `v*` 发布预构建在 GHCR 上；`DIVINE_IMAGE_TAG=<version>` 可固定其中一个，`make docker-up-prod` 则改为从源码构建。用你在 `.env` 中设置的 `DIVINE_SUPERADMIN_EMAIL` / `DIVINE_SUPERADMIN_PASSWORD` 登录。

### 1.2 `docker-compose.yml`（带注释）

```yaml
version: "3.9"

x-divine-env: &divine-env
  DATABASE_URL: postgresql+asyncpg://divine:${POSTGRES_PASSWORD}@postgres:5432/divine
  REDIS_URL: redis://redis:6379/0
  DIVINE_AUTH_SECRET: ${DIVINE_AUTH_SECRET}
  DIVINE_ENCRYPTION_KEY: ${DIVINE_ENCRYPTION_KEY}
  DIVINE_S3_ENDPOINT: http://minio:9000
  DIVINE_S3_BUCKET: ${DIVINE_S3_BUCKET:-divine-runs}
  DIVINE_S3_ACCESS_KEY: ${DIVINE_S3_ACCESS_KEY:-minioadmin}
  DIVINE_S3_SECRET_KEY: ${DIVINE_S3_SECRET_KEY:-minioadmin}
  DIVINE_LLM_PROVIDER: ${DIVINE_LLM_PROVIDER:-none}
  DIVINE_LLM_API_KEY: ${DIVINE_LLM_API_KEY:-}
  DIVINE_LLM_MODEL: ${DIVINE_LLM_MODEL:-}
  DIVINE_LLM_BASE_URL: ${DIVINE_LLM_BASE_URL:-}

services:
  web:
    image: ghcr.io/kline/divine-web:${DIVINE_VERSION:-latest}
    profiles: ["zero", "cloud", "local"]
    ports: ["8080:80"]
    depends_on:
      api: { condition: service_healthy }
    healthcheck:
      test: ["CMD", "wget", "-qO-", "http://localhost/healthz"]
      interval: 30s

  api:
    image: ghcr.io/kline/divine-api:${DIVINE_VERSION:-latest}
    profiles: ["zero", "cloud", "local"]
    environment: *divine-env
    depends_on:
      postgres: { condition: service_healthy }
      redis: { condition: service_started }
      minio: { condition: service_healthy }
    ports: ["8000:8000"]
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/health"]
      interval: 30s
      start_period: 30s

  runner:
    image: ghcr.io/kline/divine-runner:${DIVINE_VERSION:-latest}
    profiles: ["zero", "cloud", "local"]
    environment: *divine-env
    depends_on:
      api: { condition: service_healthy }
    deploy:
      replicas: 2

  postgres:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_USER: divine
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      POSTGRES_DB: divine
    volumes: ["pgdata:/var/lib/postgresql/data"]
    healthcheck:
      test: ["CMD", "pg_isready", "-U", "divine"]
      interval: 10s

  redis:
    image: redis:7-alpine
    command: ["redis-server", "--appendonly", "yes"]
    volumes: ["redisdata:/data"]

  minio:
    image: cgr.dev/chainguard/minio:latest-dev
    command: ["server", "/data", "--console-address", ":9001"]
    environment:
      MINIO_ROOT_USER: ${DIVINE_S3_ACCESS_KEY:-minioadmin}
      MINIO_ROOT_PASSWORD: ${DIVINE_S3_SECRET_KEY:-minioadmin}
    volumes: ["miniodata:/data"]
    healthcheck:
      test: ["CMD", "wget", "-q", "-O", "-", "http://localhost:9000/minio/health/ready"]

  # ── LOCAL tier add-on (opt-in via --profile local) ─────────────────────
  ollama:
    image: ollama/ollama:latest
    profiles: ["local"]
    volumes: ["ollamadata:/root/.ollama"]
    ports: ["11434:11434"]
    # set DIVINE_LLM_PROVIDER=ollama
    # set DIVINE_LLM_BASE_URL=http://ollama:11434

volumes:
  pgdata:
  redisdata:
  miniodata:
  ollamadata:

networks:
  default:
    name: divine
```

### 1.3 各层级的 profile 开关

| 层级 | 命令 | 容器集合 |
|------|---------|---------------|
| ZERO | `make docker-up`（= `docker compose -f infra/docker/docker-compose.yml --profile zero up -d`） | web, api, runner, postgres, redis, minio |
| CLOUD | `make docker-up-cloud` | 与 ZERO 相同（无额外容器；在 web UI 中配置服务商） |
| LOCAL | `make docker-up-local` | 增加 `ollama` 容器 |

提示：各层级的容器集合（几乎）相同 —— 层级是在 web UI 中按工作区提升的（Settings → LLM），不是通过编辑 `.env`。

如果你想要 Langfuse 做 LLM 可观测性，请用 [Langfuse 自己的 compose 文件](https://github.com/langfuse/langfuse)运行它，并把 `api`/`runner` 的 OTEL/Langfuse 环境变量指向它 —— 它并未打包在 Divine 的 compose 栈中。

### 1.4 `.env.example` 摘录（默认 ZERO）

```env
# === Required ===
POSTGRES_PASSWORD=divine
DIVINE_AUTH_SECRET=replace-with-32-char-random-hex
DIVINE_ENCRYPTION_KEY=replace-with-base64-32-byte-key

# === Super-admin bootstrap (first-install login) ===
DIVINE_SUPERADMIN_EMAIL=
DIVINE_SUPERADMIN_PASSWORD=
DIVINE_SUPERADMIN_WORKSPACE_NAME=Default Workspace
```

没有 LLM 的环境变量开关：层级在 web UI 中按工作区提升（Settings → LLM），密钥以 AES-GCM 加密形式存储在数据库中。

### 1.5 反向代理与 TLS

生产 compose：在前面加 `traefik` 或 `caddy` 作为 TLS 终结器。Caddy 示例：

```caddy
divine.example.com {
  reverse_proxy /api/* api:4000
  reverse_proxy /ws/*  api:4000
  reverse_proxy /sse/* api:4000
  reverse_proxy        web:80
}
```

WebSocket 与 SSE 转发到 `api`（由它处理 `Upgrade` 头）。

#### 远程 MCP 访问（mcp-relay）

Divine 自己的 MCP 服务器（`@kline/divine-mcp`）**只支持 stdio** —— 客户端必须能在存放被测项目的机器上启动它。为了让**远程** MCP 客户端（agent 运行时、其他主机上的 IDE）能通过 TLS 驱动 Divine，部署栈（`compose.deploy.yml`）附带了一个可选的 `mcp-relay` 服务：[mcp-proxy](https://github.com/sparfenyuk/mcp-proxy) 以 Streamable HTTP 传输在 `/mcp` 前面代理同一个 stdio 服务器（见 [ROADMAP M4-33](./ROADMAP.md)）。

```caddy
mcp.divine.example.com {
  reverse_proxy 127.0.0.1:4044   # compose publishes the relay on loopback only
}
```

```json
{
  "mcpServers": {
    "divine": {
      "url": "https://mcp.divine.example.com/mcp",
      "headers": { "X-API-Key": "<MCP_RELAY_TOKEN>" }
    }
  }
}
```

- **两个独立的密钥。** `DIVINE_API_KEY`（在 web UI 的 Settings → API keys 中签发）授权中继调用 Divine API；`MCP_RELAY_TOKEN` 授权客户端访问中继（`X-API-Key` 头）。两者都是必需的 —— 缺少任何一个中继都不会启动（compose 中的 `${VAR:?}`）。
- 中继子进程从 compose 继承 `DIVINE_API_URL`/`DIVINE_API_KEY`，因此工具调用打到内部 API；除 `/mcp` 之外不需要暴露任何东西。
- 底层服务器协商 MCP 协议 2024-11-05；每个连入的客户端为其会话持有一个 stdio 子进程。

### 1.7 产物存储、自适应 S3 网关与桶私密性

Divine 通过自适应双模策略交付执行产物（截图、视频回放、轨迹、日志）：

1. **直连预签名 URL（公有云 / S3 / R2 的默认方式）：**
   - 当配置了 `DIVINE_S3_PUBLIC_ENDPOINT`，或 `DIVINE_S3_ENDPOINT` 是公有 FQDN（例如 AWS S3、Cloudflare R2）时，`GET /api/v1/runs/:id/artifacts/:artId` 返回有效期 3600 秒的 S3 预签名 URL。
   - 浏览器直接从 S3/R2 下载，不占用 Divine API 的事件循环。

2. **自适应流式网关（自托管 / 私有 MinIO / VPS 时自动启用）：**
   - 若未设置 `DIVINE_S3_PUBLIC_ENDPOINT` 且 `DIVINE_S3_ENDPOINT` 指向内部地址（例如 `http://minio:9000`、`127.0.0.1`、Docker DNS `*.local`、`*.internal`），API 会自动把产物请求路由到 API 流式网关：
     `GET /api/v1/runs/:id/artifacts/:artId/raw?workspaceId=...&token=...&expires=...`
   - **能力令牌鉴权：** URL 使用限时签名的 HMAC 令牌鉴权（密钥与 `DIVINE_AUTH_SECRET` 域分离）。标准请求也接受会话 Cookie 或 `X-API-Key`。
   - **范围请求与视频流：** 完整支持 HTTP 206 部分内容范围请求（`Range: bytes=start-end`），便于视频拖拽。
   - **ETag 与缓存：** 对已完成的执行使用不可变缓存（`Cache-Control: private, max-age=86400, immutable`）并做 ETag 校验。
   - **MIME 与防 XSS 净化：** 可能可执行的 MIME 类型（SVG、HTML）被强制为 `attachment`，并附带沙箱 CSP（`media-src 'self' blob:`）。

#### 配置变量
| 变量 | 默认值 | 用途 |
|----------|---------|---------|
| `DIVINE_S3_ENDPOINT` | `http://minio:9000` | 后端服务使用的内部 S3/MinIO 端点。 |
| `DIVINE_S3_PUBLIC_ENDPOINT` | *（空）* | 可选的、用户浏览器可访问的 S3/MinIO 公网 URL。若设置，则签发直连预签名 URL。 |
| `DIVINE_S3_FORCE_GATEWAY` | `false` | 为 `true` 时，即使存在公网端点，也强制所有产物请求走流式网关。 |
| `DIVINE_S3_ENFORCE_PRIVATE` | `true` | 为 `true` 时，`minio-init` 执行 `mc anonymous set none`，以防数据公开暴露。 |

#### MinIO 桶加固与迁移
早期版本用 `mc anonymous set download` 配置演示桶。MinIO 桶现在严格私有。栈升级期间，`minio-init` 会自动强制执行 `mc anonymous set none`。若手动升级已有的自定义桶，请执行：
```bash
mc anonymous set none local/${DIVINE_S3_BUCKET}
```

---


## 2. 模式 2 —— Docker 独立运行（一体化）

面向个人爱好 / 演示场景。单个镜像通过 `supervisord` 运行 `api` + `runner` + 提供 `web` 的 nginx。Postgres + Redis 仍保持外部（不要把它们塞进同一个镜像 —— 重启即丢数据）。

### 2.1 一条命令试用

```bash
docker run --rm -p 3000:80 \
  -e DIVINE_DATABASE_URL=postgresql+asyncpg://u:p@your-pg-host/divine \
  -e DIVINE_REDIS_URL=redis://your-redis-host:6379/0 \
  -e DIVINE_AUTH_SECRET=$(openssl rand -hex 32) \
  -e DIVINE_ENCRYPTION_KEY=$(openssl rand -base64 32) \
  ghcr.io/kline/divine:latest
```

### 2.2 镜像内部结构（仅供参考）

```
ghcr.io/kline/divine        (infra/docker/Dockerfile.divine)
├── supervisord.divine.conf
│   ├── api      ← uvicorn --factory divine_api.main:create_app --port 4000
│   ├── runner   ← arq divine_runner.worker.WorkerSettings
│   └── nginx    ← serve the web dist on :80, proxy /api → :4000
└── (EXPOSE 80 4000)
```

### 2.3 适用场景与注意事项

- ✅ 快速演示、内部 POC、录屏。
- ✅ 离线/隔离网络试用（镜像自包含）。
- ❌ 不适合生产 —— 单点故障，无法横向扩展。
- ❌ 不内置本地 LLM —— 若需要 CLOUD/LOCAL，请把 `DIVINE_LLM_*` 指向外部端点。
- ⚠️ 外部 Postgres 必须装有 `pgvector` 扩展（`CREATE EXTENSION vector`）。
- ℹ️ 执行选项「Keep system awake」（`preventSleep`，默认关闭）抑制的是运行执行器那台主机的休眠，而不是查看者机器。在 docker/k8s 内部它是空操作。

---

## 3. 模式 3 —— Helm chart（k8s 生产）

### 3.1 Chart 结构

```
infra/helm/divine/
├── Chart.yaml
├── values.yaml                      ← default values (see §3.2)
├── values-zero.yaml                 ← preset ZERO tier
├── values-cloud.yaml                ← preset CLOUD tier
├── values-local.yaml                ← preset LOCAL tier (in-cluster Ollama)
└── templates/
    ├── _helpers.tpl
    ├── configmap.yaml
    ├── secret.yaml
    ├── web-deployment.yaml
    ├── web-service.yaml
    ├── web-ingress.yaml
    ├── api-deployment.yaml
    ├── api-service.yaml
    ├── api-hpa.yaml
    ├── api-pdb.yaml
    ├── runner-deployment.yaml
    ├── runner-hpa.yaml
    ├── runner-pdb.yaml
    ├── postgres-statefulset.yaml    ← opt-in, default external
    ├── redis-statefulset.yaml       ← opt-in, default external
    ├── minio-statefulset.yaml       ← opt-in, default external
    ├── migration-job.yaml           ← init container / pre-upgrade hook
    ├── networkpolicy.yaml
    └── serviceaccount.yaml
```

### 3.2 `values.yaml` schema（带注释）

```yaml
divine:
  version: "1.0.0"
  tier: zero                          # zero | cloud | local
  autonomyDefault: manual             # manual | assist | semi_auto | auto

image:
  registry: ghcr.io/divine-dev
  pullPolicy: IfNotPresent
  pullSecrets: []                     # for private registry / air-gapped

llm:
  provider: none                      # none | anthropic | openai | ollama | ...
  model: ""
  baseUrl: ""
  apiKeySecretRef:                    # reference, never inline
    name: divine-llm
    key: api-key

web:
  replicaCount: 2
  resources:
    requests: { cpu: 50m, memory: 64Mi }
    limits:   { cpu: 200m, memory: 128Mi }

api:
  replicaCount: 3
  hpa:
    enabled: true
    minReplicas: 2
    maxReplicas: 10
    targetCPUUtilizationPercentage: 70
  resources:
    requests: { cpu: 200m, memory: 512Mi }
    limits:   { cpu: 1000m, memory: 1Gi }
  podDisruptionBudget:
    minAvailable: 1

runner:
  replicaCount: 2
  hpa:
    enabled: true
    minReplicas: 1
    maxReplicas: 12
    metrics:
      - type: External
        external:
          metric: { name: divine_runs_queue_depth }
          target: { type: AverageValue, averageValue: "10" }
  resources:
    requests: { cpu: 500m, memory: 1Gi }
    limits:   { cpu: 2000m, memory: 4Gi }

ingress:
  enabled: true
  className: nginx
  hosts:
    - host: divine.example.com
      paths: [{ path: /, pathType: Prefix }]
  tls:
    - secretName: divine-tls
      hosts: [divine.example.com]

postgres:
  embedded: false                     # true → deploy in-chart StatefulSet
  external:
    host: postgres.db.svc
    port: 5432
    database: divine
    userSecretRef: { name: divine-pg, key: user }
    passwordSecretRef: { name: divine-pg, key: password }

redis:
  embedded: false
  external:
    url: redis://redis.cache.svc:6379/0

s3:
  embedded: false                     # true → deploy MinIO StatefulSet
  external:
    endpoint: https://s3.us-east-1.amazonaws.com
    bucket: divine-runs
    credentialsSecretRef: { name: divine-s3 }

persistence:
  postgres: { size: 50Gi, storageClass: gp3 }
  redis:    { size: 5Gi,  storageClass: gp3 }
  minio:    { size: 200Gi, storageClass: gp3 }

probes:
  api:
    liveness:  { path: /health, periodSeconds: 30 }
    readiness: { path: /ready,  periodSeconds: 10 }
  web:
    liveness:  { path: /healthz, periodSeconds: 30 }

networkPolicy:
  enabled: true
  egress:
    allowLLM: true                    # set false for air-gap (except LOCAL)
    allowExternalIntegrations: true   # jira/linear/slack/github

observability:
  otlpEndpoint: ""
  sentryDsnSecretRef: ""
  prometheusScrape: true

migrations:
  runAsJob: true                      # (spec) migration Job — the shipped chart has no hook; run alembic manually
```

### 3.3 安装

chart 在仓库内随附（尚无已发布的 OCI/chart 仓库）：

```bash
helm install divine infra/helm/divine -f infra/helm/divine/values.yaml
# air-gapped (LOCAL tier via in-cluster Ollama):
helm install divine infra/helm/divine -f infra/helm/divine/values-airgapped.yaml
```

升级：

```bash
helm upgrade divine infra/helm/divine -f infra/helm/divine/values.yaml
# the chart has no migration hook: run `alembic upgrade head` against the
# database first, using the same API image the chart deploys
```

### 3.4 HPA 细节

执行器根据 `divine_runs_queue_depth`（来自 `api` `/metrics` 的 gauge）伸缩。需要 `prometheus-adapter` 或 KEDA。KEDA 示例：

```yaml
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata: { name: divine-runner }
spec:
  scaleTargetRef: { name: divine-runner }
  minReplicaCount: 1
  maxReplicaCount: 12
  triggers:
    - type: prometheus
      metadata:
        serverAddress: http://prometheus.monitoring.svc:9090
        metricName: divine_runs_queue_depth
        threshold: "10"
        query: max(divine_runs_queue_depth)
```

### 3.5 探针

| Pod | 存活探针 | 就绪探针 | 启动 |
|-----|----------|-----------|---------|
| api | `GET /health` | `GET /ready`（DB+Redis+S3 检查） | 60 秒宽限 |
| runner | TCP 8080（内置 healthz） | TCP + Redis ping | 30 秒 |
| web | `GET /healthz` | `GET /healthz` | 10 秒 |

### 3.6 PodDisruptionBudget

`api` 与 `runner` 默认 `minAvailable: 1`。可通过 `values.yaml` 覆盖。

### 3.7 NetworkPolicy

默认规则：

| 源 | 目标 | 允许 |
|--------|------|---------|
| web | api | TCP/8000 |
| api | postgres / redis / minio | 是 |
| api | LLM 服务商（出站） | 由 `networkPolicy.egress.allowLLM` 控制 |
| api | 集成（jira/linear/slack/github） | 由 `allowExternalIntegrations` 控制 |
| runner | api | TCP/8000（回调） |
| runner | MCP 服务器 Pod | 是 |
| runner | LLM 服务商（出站） | 由 `allowLLM` 控制 |

**离线/隔离网络**：设置 `tier=zero`、`networkPolicy.egress.allowLLM=false`，并通过 `image.pullSecrets` 使用内部镜像仓库。

---

## 4. 运维

### 4.1 备份策略

| 层级 | 策略 | 频率 |
|-------|----------|-----------|
| Postgres | `pg_dump --format=custom` 到 S3 / 对象存储 | 每 6 小时 |
| Postgres WAL | wal-g / pgbackrest（流式） | 持续 |
| MinIO 产物 | `mc mirror` 到远端桶 | 每 24 小时 |
| 加密密钥 | sealed-secrets / 外部 KMS —— **集群外** | 手动轮转 ≥ 90 天 |

CronJob 示例（k8s）：

```yaml
apiVersion: batch/v1
kind: CronJob
metadata: { name: divine-pgbackup }
spec:
  schedule: "0 */6 * * *"
  jobTemplate:
    spec:
      template:
        spec:
          restartPolicy: OnFailure
          containers:
            - name: dump
              image: postgres:16
              command: ["/bin/sh", "-c"]
              args:
                - |
                  pg_dump $DATABASE_URL --format=custom \
                    | aws s3 cp - s3://divine-backup/pg/$(date +%F-%H).dump
              envFrom: [{ secretRef: { name: divine-backup-env }}]
```

### 4.2 恢复演练

1. 准备全新集群 / 命名空间。
2. 恢复 Postgres：`pg_restore --clean --if-exists -d $DATABASE_URL <dump>`。
3. 恢复 MinIO：`mc mirror s3://remote/ minio/local/`。
4. 应用同一份 `DIVINE_ENCRYPTION_KEY` Secret（缺少它，加密的 LLM 配置无法读取）。
5. 用完全相同的版本执行 Helm 安装（版本不匹配 → alembic 可能被降级阻塞）。
6. 冒烟：登录 → 打开一个旧执行 → 验证产物可以下载。
7. 运行 Divine 自己的冒烟测试集（dogfood）。

生产环境该演练**每季度必须执行**。

### 4.3 升级路径

| 步骤 | 操作 |
|------|------|
| 1 | 阅读 CHANGELOG，检查破坏性变更（数据模型、环境变量重命名） |
| 2 | `helm diff upgrade` 预览 |
| 3 | 迁移：在升级前运行 `alembic upgrade head`（实际发布的 chart 没有 Helm hook） |
| 4 | `api` 蓝绿：新 ReplicaSet 滚动，旧实例逐步排空 |
| 5 | `runner` 滚动 —— 长时间运行的任务通过 `SIGTERM` 配合 `90s` 宽限期排空 |
| 6 | 检查 `/capabilities` 是否存在层级不匹配（以防服务商被无意替换） |
| 7 | 回滚：`helm rollback divine <revision>` —— 仅限降级安全的迁移 |

### 4.3b MCP 桌面端安装渠道（Homebrew / Scoop）

`brew install kline/tap/divine-mcp` 与 `scoop install divine-mcp`
会从此仓库自动发布：

| 阶段 | 位置 |
|------|------|
| 1 | 打 tag `v*` → npm 发布（OIDC） |
| 2 | `scripts/build-dist-bundle.sh` 构建自包含 tarball（内置 `node_modules`、`.cmd` shim）及其 `.sha256` |
| 3 | tarball 附加到该 tag 的 GitHub Release |
| 4 | `scripts/publish-installers.sh` 渲染 `packaging/*.tmpl` 并推送到 `kline/homebrew-tap` 与 `kline/scoop-bucket` |

两个 formula 都声明 `node` + `uv` 为依赖；tarball 只内置
JavaScript，Python 运行时仍由 `uv` 在首次运行时提供。

请编辑 `packaging/*.tmpl`，绝不要直接改已发布的 tap/bucket 文件 —— 下次发布会覆盖它们。涉及的唯一密钥是 `TAP_PUBLISH_TOKEN`（对两个分发仓库有写权限）；其余都使用当次运行的 `GITHUB_TOKEN` 或 OIDC。

### 4.4 资源规格建议

| 规格 | 活跃用户 | 并发执行 | Postgres | Redis | 执行器副本 | API 副本 |
|---------|-------------|-----------------|----------|-------|-----------------|--------------|
| 小型 | ≤25 | ≤5 | 2 vCPU / 4Gi / 20Gi | 1Gi | 1–2 | 2 |
| 中型 | 25–250 | 5–25 | 4 vCPU / 16Gi / 100Gi | 4Gi | 2–6 | 3–5 |
| 大型 | 250–2000 | 25–200 | 8 vCPU / 64Gi / 500Gi + 副本 | 16Gi | 4–20 | 5–15 |

注意：在 CLOUD 层级，LLM 成本随执行量线性增长 —— 在 Settings → LLM 中设置预算守卫（v1.x）。

### 4.5 并发与 MCP 池调优

五个环境变量驱动执行器的并行度与 MCP 层的公平队列背压。可按副本通过 Helm `values.yaml` 设置，或按进程通过 `.env` 设置。

| 环境变量 | 默认值 | 说明 |
|---------|---------|-------------|
| `DIVINE_RUNNER_CONCURRENCY` | `4` | 每个 worker 进程并行执行的 ARQ 任务数。横向扩展靠增加执行器副本；纵向扩展靠提高此值。旧名 `DIVINE_RUNNER_MAX_JOBS_CONCURRENT` 为其别名。 |
| `DIVINE_RUNNER_MAX_RETRIES` | `2` | 每个任务的 ARQ 重试预算。瞬时失败时 ARQ 会把协程重新入队至多这么多次，之后才判定任务失败。 |
| `DIVINE_RUNNER_JOB_TIMEOUT_SECONDS` | `1800` | 单次 `run_test_case` 调用的硬性墙钟预算。长 E2E 测试集需调高；按步骤的超时在 MCP 服务商层单独执行（`call_timeout_seconds`）。 |
| `DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE` | `16` | 每个工作区在所有服务商上并发 MCP 会话的上限。通过公平 FIFO 的 `asyncio.Condition` 队列执行（见 [MCP_PLUGINS.md § 8](./MCP_PLUGINS.md)）。 |
| `DIVINE_MCP_QUEUE_TIMEOUT_SECONDS` | `30` | 一次 MCP 获取工作区槽位最多等待多久，超时抛出 `McpPoolExhausted`（表现为步骤错误 `reason=POOL_EXHAUSTED`）。 |

经验法则：当所有执行都指向同一工作区时，每个副本的 `DIVINE_RUNNER_CONCURRENCY × average_steps_per_run` 不应超过 `DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE`，否则队列会经常堆积。多租户部署可以用高得多的并发，因为上限是*按工作区*的。

---

## 5. 按层级划分的环境变量矩阵

| 变量 | ZERO（默认） | LOCAL | CLOUD |
|----------|----------------|-------|-------|
| `DIVINE_LLM_PROVIDER` | `none` | `ollama` / `llamacpp` / `vllm` / `lmstudio` | `anthropic` / `openai` / `gemini` / `groq` / `openrouter` / `azure` / `bedrock` / `vertex` / `deepseek` |
| `DIVINE_LLM_API_KEY` | 空 | 空（或内部令牌） | 必需 |
| `DIVINE_LLM_MODEL` | 空 | `ollama/llama3.1` | 因服务商而异 |
| `DIVINE_LLM_BASE_URL` | 空 | `http://ollama:11434` | 可选（Azure / OpenAI 兼容） |
| 额外服务 | —— | `ollama` 容器 / 外部 | ——（用 SaaS） |
| 需要出站 | 否（离线可用） | 否（集群内 LLM） | 是（LLM API） |
| AI 功能 | 关 | 开 | 开 |
| Compose profile | `--profile zero` | `--profile local` | `--profile cloud` |
| Helm values 预设 | `values-zero.yaml` | `values-local.yaml` | `values-cloud.yaml` |

各层级的行为细节（端点、校验、执行器决策树）：[CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)。

### 5.1 k8s 生产部署的本地 LLM 后端兼容性

并非每个 LOCAL 后端都能打包为服务端容器。选择正确的后端对 Helm/Kubernetes 部署很重要：

| 后端 | 可容器化 | 推荐用于生产 |
|---------|:--------------:|:--------------------:|
| Ollama | ✓（官方 Docker 镜像 `ollama/ollama`） | ✓ —— CPU 或 GPU 节点，最简单的默认选择 |
| vLLM | ✓（官方 Docker 镜像 `vllm/vllm-openai`，需要 GPU） | ✓ —— GPU 节点池，吞吐最高 |
| llama.cpp | ✓（服务器模式 `ggerganov/llama.cpp:server`） | ✓ —— 纯 CPU 边缘场景，轻量 |
| LM Studio | ✗（桌面 GUI 应用，无无头容器） | ✗ —— 仅适用于开发/笔记本 |

生产环境的 LOCAL 层级请使用 **Ollama**（CPU/GPU）或 **vLLM**（GPU）；**llama.cpp** 对纯 CPU 边缘部署同样适用。**LM Studio** 可用于开发，但因缺少无头容器而**无法部署到 k8s** —— 把它留给本地笔记本实验，部署前切换到 Ollama/vLLM。Helm chart 的 `values-local.yaml` 预设默认在集群内附带 Ollama（[§3.1](#31-chart-structure)）。

---

## 6. 故障排查

| 现象 | 可能原因 | 修复 |
|---------|--------------|-----|
| API 容器反复重启 | `DIVINE_ENCRYPTION_KEY` 长度不对 | 用 `openssl rand -base64 32` 重新生成 |
| 即使设置了环境变量，`GET /capabilities` 仍始终为 ZERO | 改完 `.env` 后忘了重启 `api` | `docker compose restart api runner` |
| 执行器队列持续堆积 | HPA 未接通 / `runs_queue_depth` 指标为空 | 检查 Prometheus 抓取的 `/metrics` 是否可达 |
| Alembic 升级失败 | 尚未创建 `pgvector` 扩展 | 以超级用户执行 `CREATE EXTENSION IF NOT EXISTS vector;` |
| LOCAL 下 LLM 调用超时 | Ollama 尚未拉取模型 | `docker compose exec ollama ollama pull llama3.1` |
| WS 连接反复断开 | Ingress 超时 < 60s | 设置 `nginx.ingress.kubernetes.io/proxy-read-timeout: "3600"` |

---

## 7. 交叉引用

- 服务架构 → [ARCHITECTURE.md](./ARCHITECTURE.md)
- 层级语义 → [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)
