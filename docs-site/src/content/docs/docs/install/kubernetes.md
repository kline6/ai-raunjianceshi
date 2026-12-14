---
title: 在 Kubernetes 上安装
description: 用内置的 Helm chart 把 Divine 部署到 Kubernetes，包括离线（air-gapped）配置。
---

Divine 在 `infra/helm/divine/` 提供 Helm chart，用于生产与
多副本部署。该 chart 分别部署 `api`、`web` 和 `runner`
组件；Postgres、Redis 和对象存储则按外部服务准备。

## chart 会部署什么

- `api` Deployment（FastAPI，端口 4000）加 ClusterIP Service
- `web` Deployment（由 nginx 提供 UI，端口 80）加 ClusterIP Service
- `runner` Deployment（ARQ worker；没有 Service，它从 Redis 拉取任务）
- 含 LLM、S3 与 Redis 设置的 ConfigMap
- 含 `DIVINE_AUTH_SECRET` 和 `DIVINE_ENCRYPTION_KEY` 的 Secret
- ServiceAccount、PodDisruptionBudget、可选的 HorizontalPodAutoscaler、
  可选的 NetworkPolicy、可选的集群内 Ollama

该 chart 不部署 Postgres、Redis 或 MinIO，也不创建
Ingress。请自备数据存储，并用你自己的
ingress controller 或负载均衡器把 `web` Service 暴露出去。

## 环境要求

- Kubernetes 1.27 或更高
- Helm 3
- 带 `pgvector` 扩展的外部 PostgreSQL 16
- 外部 Redis
- 外部 S3 兼容对象存储（MinIO、S3 等）

## 安装

chart 从仓库检出安装：

```bash
git clone https://github.com/kline6/ai-raunjianceshi && cd ai-raunjianceshi

helm install divine infra/helm/divine \
  --namespace divine --create-namespace \
  -f infra/helm/divine/values.yaml
```

首次安装之前，先创建 values 中引用的 Postgres 凭据 Secret
（默认是名为 `divine-pg` 的 Secret，含 `user` 与 `password` 键）：

```bash
kubectl -n divine create secret generic divine-pg \
  --from-literal=user=divine \
  --from-literal=password=<strong-password>
```

:::note
该 chart 没有数据库迁移钩子。首次启动前，用与 chart 所部署的同一个
API 镜像对你的数据库执行 `alembic upgrade head`（在 compose 栈中，
它是在 `/app/packages/db` 下执行
`uv run --project /app alembic upgrade head`）。
:::

## 关键 values

| Value | 默认值 | 用途 |
|-------|---------|---------|
| `divine.autonomyDefault` | `manual` | 默认自主度级别 |
| `image.registry` | `ghcr.io/divine-dev` | 镜像仓库。已发布的镜像位于 `ghcr.io/kline`（随 `v*` 发布推送），因此要设置 `image.registry: ghcr.io/kline` 才能拉到它们 |
| `image.apiRepository` / `webRepository` / `runnerRepository` | `divine-api` / `divine-web` / `divine-runner` | 各组件镜像名 |
| `image.tag` | `0.1.0` | 镜像 tag |
| `image.pullSecrets` | `[]` | 用于私有或镜像仓库 |
| `llm.enabled` / `llm.provider` / `llm.model` / `llm.baseUrl` | `false` / `none` / 空 | LLM 接线（供离线 overlay 使用） |
| `llm.apiKeySecretRef` | 空 | 服务商密钥的 Secret 引用，永远不要内联 |
| `api.replicaCount` / `web.replicaCount` / `runner.replicaCount` | `2` / `2` / `2` | 各组件副本数 |
| `postgres.host` / `port` / `database` | `postgres` / `5432` / `divine` | 外部数据库位置 |
| `postgres.userSecretRef` / `passwordSecretRef` | `divine-pg` | 凭据 Secret 引用 |
| `redis.url` | `redis://redis:6379/0` | 外部 Redis URL |
| `s3.endpoint` / `s3.bucket` | `http://minio:9000` / `divine-artifacts` | 外部对象存储 |
| `serviceAccount.create` | `true` | 专用 ServiceAccount |

默认情况下所有 Pod 都以严格的安全上下文运行：非 root（UID
1000）、只读根文件系统、禁止提权、丢弃全部 capabilities。

## 密钥

首次安装时，chart 会为 `DIVINE_AUTH_SECRET` 和
`DIVINE_ENCRYPTION_KEY` 生成随机值，并存放在发布版本的 Secret 中。模板
使用了 `lookup` 守卫，因此该 Secret 只创建一次，并在
`helm upgrade` 之间保持不变：会话签名密钥与加密密钥不会随
升级而轮换。

:::caution
请把发布版本的 Secret 备份到集群之外。`DIVINE_ENCRYPTION_KEY` 负责静态加密
按工作区保存的 LLM 配置；一旦 Secret 丢失，这些已存储的
配置将无法读取。
:::

## 扩缩容与可用性

- **副本数。** `api`、`web` 和 `runner` 默认各 2 个副本。
- **自动扩缩。** `autoscaling.enabled` 是全局开关（默认 `false`）。
  开启后，`api` 在 CPU 利用率 70% 时于 2 到 10 个副本之间扩缩，`web`
  在 2 到 6 之间扩缩。可按组件在 `autoscaling.api` 与
  `autoscaling.web` 下调整。
- **PodDisruptionBudget。** 默认启用，`minAvailable: 1`，因此
  主动中断永远不会让某个组件完全下线。

执行器通过增加副本数（每个副本都从 Redis 拉取任务）或提高每个进程的
`DIVINE_RUNNER_CONCURRENCY` 来扩展。执行器与 MCP
连接池的调优变量参见[环境变量参考](/docs/reference/environment/)。

## 网络策略

`networkPolicy.enabled`（默认 `false`）会安装一条默认拒绝策略，
并附带白名单：

```yaml
networkPolicy:
  enabled: true
  ingressFromNamespaceLabels:
    kubernetes.io/metadata.name: ingress-nginx
  egressCidrs:
    - 10.20.0.0/16   # your postgres / redis / s3 CIDRs
```

`ingressFromNamespaceLabels` 选定你的 ingress controller 所在的命名空间；
`egressCidrs` 应当列出你的数据存储所在的 CIDR。策略开启后，
除此之外的东西都进不来也出不去。

## 离线安装

`values-airgapped.yaml` overlay 配置的是一种没有外网出口的部署：
镜像来自内部仓库镜像，LLM 推理来自集群内 Ollama，
出口流量锁定在你的数据存储 CIDR 上。

```bash
helm install divine infra/helm/divine \
  --namespace divine --create-namespace \
  -f infra/helm/divine/values-airgapped.yaml
```

该 overlay 具体改了什么：

```yaml
image:
  registry: registry.internal:5000/divine   # your in-cluster mirror

llm:
  enabled: true
  provider: ollama
  model: llama3.1
  baseUrl: http://divine-ollama:11434       # the in-cluster Ollama Service

ollama:
  enabled: true
  image: registry.internal:5000/ollama/ollama:0.3.12

networkPolicy:
  enabled: true
  egressCidrs:
    - 10.0.0.0/8                             # replace with your datastore CIDRs

autoscaling:
  enabled: true
```

安装之前，请把每个镜像（三个 Divine 镜像加 Ollama）都推送到你的内部
仓库。集群内 Ollama 默认 requests 为 1 CPU / 4 Gi、limits 为
4 CPU / 12 Gi，并为模型分配 20 Gi 持久卷；可在 `ollama.resources` 与
`ollama.persistence` 下调整。

## 升级

```bash
helm upgrade divine infra/helm/divine -f infra/helm/divine/values.yaml
```

把数据库迁移作为升级流程的一部分来执行（参见
安装一节的说明）。用 `helm rollback divine <revision>` 回滚。

## 下一步

- [自托管指南](/docs/guides/self-hosting/)：TLS、备份与运维
- [Docker Compose 安装](/docs/install/docker/)：单主机替代方案
- [LLM 就绪状态](/docs/reference/llm-readiness/)：在 MCP 与执行之前校验工作区模型
- [环境变量参考](/docs/reference/environment/)
