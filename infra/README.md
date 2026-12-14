# Divine 基础设施

两种受支持的部署形态。两者都默认 **ZERO** 层（无 LLM）；工作区从 Web 界面自行
升级（`Settings → LLM`）。

## 目录布局

```
infra/
├── docker/
│   ├── docker-compose.yml       ← full local/prod-like stack
│   ├── Dockerfile.api           ← FastAPI backend
│   ├── Dockerfile.web           ← Vite build → nginx
│   ├── Dockerfile.runner        ← ARQ worker (MCP step dispatch)
│   ├── Dockerfile.divine       ← all-in-one image (supervisord)
│   ├── nginx.conf               ← web reverse proxy → api
│   └── supervisord.divine.conf ← process tree for the all-in-one image
└── helm/divine/                ← Kubernetes chart
    ├── values.yaml              ← defaults (per-service deployments)
    ├── values-airgapped.yaml    ← air-gapped overrides (LOCAL tier via Ollama)
    └── templates/               ← api/web/runner deployments, PDB, Ollama
```

## 本地 / 类生产（Docker Compose）

```bash
cp .env.example .env      # set DIVINE_AUTH_SECRET + super-admin credentials
make docker-up            # pulls prebuilt ghcr images; = docker compose -f infra/docker/docker-compose.yml --profile zero up -d
open http://localhost:3000
```

配置档：

- `--profile local` —— 为 LOCAL 层增加一个 **Ollama** 服务
  （气隙环境推理）。

仅基础设施模式（把应用进程跑在宿主机上 —— 日常开发循环）：

```bash
docker compose -f infra/docker/docker-compose.yml up -d postgres redis minio
make dev                  # api :4000 + web :3000 + runner
```

## Kubernetes（Helm）

```bash
helm install divine infra/helm/divine -f infra/helm/divine/values.yaml
# air-gapped:
helm install divine infra/helm/divine -f infra/helm/divine/values-airgapped.yaml
```

该 chart 分别部署 api/web/runner，并带一个 PodDisruptionBudget；
Postgres/Redis/对象存储按外部服务对待（在 `values.yaml` 里设置它们的
URL）。

## CI 镜像

`.github/workflows/ci.yml`（`build-images` 作业）在每次 push 时构建所有
Dockerfile —— 不发布，缓存走 GHA。发布发生在 `v*` 标签上
（镜像与 npm 启动器用同一个工作区构建，因此共享同一个版本）：
`.github/workflows/release-images.yml` 推送
`ghcr.io/kline/{divine-api,divine-runner,divine-web,divine}`，同时带
版本标签与 `latest`。compose 文件拉取这些预构建镜像；
`DIVINE_IMAGE_TAG` 可固定版本，而 `make docker-up-prod` 改为本地构建。

完整部署指南（环境变量、TLS、备份、气隙检查清单）：
[docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md)。
