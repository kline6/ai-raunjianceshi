# docs/ARCHITECTURE.md

> Divine **OSS pivot**（Python/FastAPI、MCP 原生、BYO LLM）的技术栈、服务与部署拓扑。新增/替换组件时，必须同步提供针对本文档的 diff。

> **当前就绪状态契约：** 模型服务商层级与 MCP sampling 已移除。
> MCP、执行与 AI 能力都要求工作区 LLM 已通过校验，并统一走服务端 LLM 代理。
> 下文任何较早的层级引用均为历史内容，以
> [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md) 为准。

> ℹ️ **当前已构建：** `apps/api`、`apps/runner`、`apps/web`、`packages/db|mcp|core|shared`。`packages/agent` 的 LLM 基础已构建（M3-1..M3-5）：LiteLLM 服务商层（惰性导入、ZERO-safe）+ 确定性 mock、4 种模式的 LangGraph 状态机、版本化提示词 + 漂移守卫、`LLMConfig` API/UI + 层级刷新。LLM 驱动的生成器（M3-6..M3-9）、运行时翻译（M3-10）、诊断接线（M3-11）、对话/流式（M3-12/13）、成本+自主度（M3-14..16）以及评测 CI 任务尚未构建。见 [ROADMAP.md](./ROADMAP.md)。

---

## 1. 高层拓扑

```
┌──────────────────────────────────────────────────────────────────────┐
│                       Browser (SPA, Vite/React)                      │
│                                                                      │
│   apps/web ─── HTTP REST ───┐         ┌─── WebSocket / SSE ────┐     │
└─────────────────────────────┼─────────┼──────────────────────────┘
                              ▼         ▼
                  ┌──────────────────────────────┐
                  │     apps/api (FastAPI)       │
                  │  • REST + Pydantic v2 schemas│
                  │  • WS / SSE gateway          │
                  │  • Auth (FastAPI-Users)      │
                  │  • Capability resolver       │
                  └──────────────┬───────────────┘
                                 │
   ┌────────────────┬────────────┼─────────────┬──────────────────┐
   ▼                ▼            ▼             ▼                  ▼
┌─────────┐  ┌─────────────┐ ┌──────────┐ ┌──────────┐  ┌──────────────────┐
│ Postgres│  │ Redis (ARQ  │ │ MinIO /  │ │  LLM     │  │  MCP server pool │
│ 16 +    │  │ queue+      │ │ S3       │ │  (BYO,   │  │  (browser-use,   │
│ pgvector│  │ pub/sub)    │ │ artifacts│ │  via     │  │   playwright,    │
│         │  │             │ │          │ │  LiteLLM)│  │   api-mcp, ...)  │
└─────────┘  └──────┬──────┘ └──────────┘ └────┬─────┘  └────────┬─────────┘
                    │                          │                 │
                    ▼                          │                 │
        ┌──────────────────────────┐           │                 │
        │  apps/runner (ARQ worker)│◀──────────┘                 │
        │  • dequeue run jobs      │                             │
        │  • execute step.code     │◀────────────────────────────┘
        │  • agentic translate via │   (MCP stdio / SSE / WS)
        │    packages/agent        │
        │  • stream logs via Redis │
        │    pub/sub → WS/SSE      │
        │  • upload artifacts→S3   │
        └──────────────────────────┘
```

LLM 服务商为 **BYO**（Bring-Your-Own，自带密钥）——经 LiteLLM 路由。所有 AI 操作都要求工作区 LLM 已通过校验；不存在无 LLM 模式。见 [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)。

---

## 2. Monorepo 布局

```
divine/
├── apps/
│   ├── web/          ← Vite 6 + React 19 + TS (SPA, no SSR)
│   ├── api/          ← FastAPI 0.115 + Uvicorn
│   └── runner/       ← ARQ worker, dequeues run jobs
├── packages/
│   ├── agent/        ← LiteLLM router + LangGraph orchestrator + capability/autonomy gates
│   ├── core/         ← capability resolver, autonomy resolver, shared domain logic
│   ├── db/           ← SQLAlchemy 2 (async) models + Alembic migrations + seed
│   ├── mcp/          ← MCP client wrapper, plugin registry, transport adapters
│   └── shared/       ← Pydantic v2 schemas, enums, error codes
├── infra/
│   ├── docker/       ← Dockerfile per service + supervisord cfg (standalone image)
│   └── helm/         ← Helm chart `divine/` for k8s
├── docs/             ← markdown specs (you are reading these)
├── pyproject.toml    ← uv workspace root
└── pnpm-workspace.yaml
```

**为什么用 monorepo：**
- `packages/shared` 里的 Pydantic schema 同时被 `api` 与 `runner` 导入 → 契约一致。
- 一个原子 PR 可以同时改动数据库迁移 + 端点 + UI。
- LangGraph 与 LiteLLM 被 `api`（生成、对话）和 `runner`（执行、诊断）共享。

前端使用 pnpm；后端使用 `uv`（uv workspace，一个根 `pyproject.toml` + 每个包各自的配置）。

---

## 3. 服务细节

### 3.1 `apps/web` —— 前端

| 方面 | 选型 |
|--------|--------|
| 构建 | Vite 6 |
| 框架 | React 19 + TypeScript 5.6 |
| 路由 | TanStack Router（基于文件、类型安全） |
| 数据获取 | TanStack Query（服务端状态缓存） |
| 样式 | Tailwind 4 + `@layer base` 设计令牌（见 `CLAUDE.md` §3.3） |
| UI 基础组件 | shadcn/ui（Radix）—— Dialog、Popover、Tooltip、Tabs |
| AI UI | `@ai-sdk/react`（流式对话）+ `assistant-ui`（工具渲染） |
| 表单 | React Hook Form + Zod resolver |
| 实时 | 原生 `WebSocket` + `EventSource`（SSE） |
| 状态 | 局部：React state。服务端：TanStack Query。全局（能力、自主度、AI 面板）：Zustand |
| 认证 | Bearer token（httpOnly cookie 或请求头），OAuth 回调走 API |
| 图标 | Lucide React |
| 字体 | Geist Sans + Geist Mono（自托管，无外部 CDN —— 便于离线隔离环境） |

**部署：** 静态构建（`pnpm --filter web build` → `dist/`），由 nginx 容器提供服务。

### 3.2 `apps/api` —— 后端

| 方面 | 选型 |
|--------|--------|
| 框架 | FastAPI 0.115 |
| ASGI 服务器 | Uvicorn（多 worker），置于 nginx 之后或直接暴露 |
| Schema | Pydantic v2（所有请求/响应模型） |
| 认证 | FastAPI-Users（session + Bearer JWT）+ OAuth 服务商（Google、GitHub） |
| 授权 | 手写 `assert_can(user, action, resource)` 策略模块，位于 `packages/core/authz.py`（角色：owner、admin、qa、viewer） |
| 实时 | FastAPI 原生 `WebSocket` + `EventSource`（SSE）—— 不使用 Socket.io |
| 数据库 | 通过 `asyncpg` 使用 SQLAlchemy 2 async，每请求一个会话 |
| 队列生产者 | ARQ client（入队） |
| 限流 | `slowapi`（按 IP）+ 自定义工作区级限流器 |
| 可观测性 | OpenTelemetry FastAPI instrumentation → OTLP exporter |
| 日志 | `structlog`，JSON 输出到 stdout |
| 能力门禁 | `packages/core/capabilities.py` 解析器 —— 启动时运行，通过 `GET /capabilities` 暴露 |
| 文档导出 | UAT 验收报告 PDF 通过 **fpdf2**（纯 Python，无系统库）+ Pillow 处理证据图片 —— 确定性 ZERO 层级。中文标签需要 CJK 字体：按 `DIVINE_UAT_FONT` → 包内 `assets/NotoSansSC-Regular.otf` → 系统 Noto/Deng/微软雅黑 的顺序探测，缺失时回退英文标签。刻意选择纯 Python，使 `POST /api/v1/projects/{id}/exports/uat` 在 Docker **和** npx 本地包中行为一致（无需原生 pango/cairo）。 |

**已挂载路由：**
- `/api/v1/*` —— 版本化 REST
- `/capabilities` —— 公开，返回层级 + 功能矩阵
- `/health` —— 存活探针
- `/ready` —— 就绪探针（检查 DB、Redis、MinIO）
- `/metrics` —— Prometheus 抓取端点
- `/ws/runs/{id}` —— 实时执行日志的 WS 升级
- `/sse/runs/{id}` —— SSE 备选（对代理更友好）

**部署：** Docker 镜像，ingress 之后 2 个以上副本。见 [DEPLOYMENT.md](./DEPLOYMENT.md)。

### 3.3 `apps/runner` —— 测试执行器

| 方面 | 细节 |
|--------|--------|
| 类型 | ARQ worker（`arq.worker.Worker`），长期运行的异步进程 |
| 并发 | 每个 worker `max_jobs=8`，自动伸缩 2–N（HPA 基于队列深度） |
| MCP 客户端 | `packages/mcp` —— 通过 stdio / SSE / WebSocket 连接 |
| 步骤引擎 | 每个步骤一棵判定树（见 [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md) §8） |
| 智能体步骤 | 当 `step.code` 为空 → 经工作区 LLM 翻译 → MCP 调用；LLM 未就绪 → `ERROR` `LLM_NOT_READY` |
| 输出 | 把日志行流式写入 Redis pub/sub 频道 `run:{id}` → `api` 经 WS/SSE 扇出 |
| 产物 | 上传到 MinIO/S3（`s3://{bucket}/runs/{run_id}/{step_idx}/`） |
| 沙箱 | 每个 job 独立临时工作目录，成功/失败后清理 |

**部署：** Docker 镜像，HPA 目标 `runner_queue_depth > 10` → 扩容。

### 3.4 `packages/agent` —— AI 核心

| 方面 | 细节 |
|--------|--------|
| LLM 路由 | **LiteLLM** —— 单一客户端对接 100+ 服务商（Anthropic、OpenAI、Gemini、Groq、Bedrock、Vertex、Ollama、llama.cpp、vLLM、LMStudio、OpenRouter、DeepSeek、Azure） |
| 编排器 | **LangGraph** —— 4 种智能体模式的确定性状态机：`generation`、`execution`、`diagnosis`、`conversation` |
| 提示词 | 在 `packages/agent/prompts/` 中版本化管理 —— 命名 `v{N}/{task}.md`。`AgentSession.prompt_version` 会记录到 DB |
| 能力门禁 | 每个 LLM 入口都依赖 `require_llm_ready` / `ensure_llm_ready` —— 快速失败并返回 `409 LLM_NOT_READY` |
| 自主度门禁 | `@require_autonomy(min="assist")` 装饰器，用于需要自动批准的操作用 |
| 缓存 | LiteLLM 缓存（Redis）+ 可用时的服务商原生提示词缓存（Anthropic ephemeral、Gemini context） |
| 成本追踪 | `litellm.completion_cost(response)` → `AgentSession.cost_usd` |
| 评测框架 | `packages/agent/evals/` —— 黄金用例 + 兼容 LangSmith 的执行器（每周 CI 任务） |
| 可观测性 | 可选 Langfuse 客户端 —— 设置 `DIVINE_LANGFUSE_*` |

各模式细节见 `docs/AI_AGENT.md`。

### 3.5 `packages/db` —— 数据库

PostgreSQL 16 + **pgvector** 扩展（OSS v1.0 的单一数据库目标）。

- SQLAlchemy 2（async）模型位于 `packages/db/models/`
- Alembic 迁移位于 `packages/db/alembic/versions/`
- 种子脚本 `packages/db/seed.py` —— 创建演示工作区「示例零售」
- 不再持久化 embedding：原先的 `DocumentChunk.embedding` pgvector 列已在迁移 0045 中删除（RAG 设计被 agent-first 流程取代）；`DIVINE_EMBEDDINGS_BACKEND` 环境变量与 `--embeddings-dim` 迁移参数已不存在。语义测试用例检索按需生成 embedding（不存储向量）。
- FTS 回退通过 `tsvector` 列 `DocumentChunk.search_tsv` —— 始终生效，包括 ZERO 层级

完整 schema：`docs/DATA_MODEL.md`。

### 3.6 `packages/mcp` —— MCP 插件层

| 方面 | 细节 |
|--------|--------|
| SDK | `mcp` Python SDK（Anthropic 官方） |
| 传输 | stdio、SSE、WebSocket —— 每个已注册服务器可选 |
| 注册表 | 静态 YAML `packages/mcp/registry/default.yaml`（内置服务商）+ DB 表 `mcp_provider`（用户自加） |
| 插件加载器 | 步骤首次使用某服务商时惰性实例化客户端，按工作区池化 |
| 路由 | `target_kind`（BE_REST / BE_GRAPHQL / FE_WEB / DATA / INFRA / CUSTOM）→ 默认 MCP 服务商，可按步骤覆盖 |

细节：[MCP_PLUGINS.md](./MCP_PLUGINS.md)。

---

## 4. 外部集成

| 服务 | 用途 | SDK / 机制 |
|---------|--------|-----------------|
| LLM 服务商（任意 100+） | LLM 补全 / embedding | LiteLLM router |
| Jira Cloud | 议题跟踪 | REST API v3（httpx） |
| Linear | 议题跟踪 | 经 httpx 调用 GraphQL |
| Slack | 通知 | Incoming webhook |
| GitHub | Webhook + 提交 + App | `PyGithub` / httpx |
| GitLab | Webhook | 经 httpx 调用 REST v4 |
| Browser-Use MCP | 浏览器自动化 | MCP stdio |
| Playwright MCP | 浏览器自动化 | MCP stdio |
| api-mcp / graphql-mcp / postgres-mcp / kubernetes-mcp | 内置 MCP 服务器 | MCP stdio/SSE |
| mcp-proxy（部署栈 `mcp-relay`） | 把仅支持 stdio 的 `@kline/divine-mcp` 以 Streamable HTTP 暴露给远程客户端 | 见 [`mcp-relay/Dockerfile`](../mcp-relay/Dockerfile) 中的 npm `mcp-proxy` —— X-API-Key 前置鉴权，stdio 子进程（[ROADMAP M4-33](./ROADMAP.md)） |
| Sign in with ChatGPT | 工作区 OpenAI 配置的 LLM 凭据 | 经 httpx 走 `auth.openai.com` 的 device-code / PKCE（`packages/core/chatgpt_oauth.py`） |
| Google OAuth | 单点登录 | FastAPI-Users OAuth client |
| GitHub OAuth | 单点登录 | FastAPI-Users OAuth client |

每个议题跟踪集成在 `apps/api/integrations/<vendor>.py` 中都有一个适配器，接口统一：

```python
class IssueTrackerAdapter(Protocol):
    async def create_issue(self, input: CreateIssueInput) -> Issue: ...
    async def update_issue(self, id: str, patch: UpdateIssueInput) -> Issue: ...
    async def link_external(self, issue_id: str, refs: list[ExternalRef]) -> None: ...
```

---

## 5. 环境变量

命名：`DIVINE_<SCOPE>_<KEY>`。`.env.example` 中的默认值 = **ZERO 层级**，无需 LLM 即可运行。

**必需（所有层级）：**

```env
DATABASE_URL=postgresql+asyncpg://divine:divine@postgres:5432/divine
REDIS_URL=redis://redis:6379/0
DIVINE_AUTH_SECRET=<32-char random>
DIVINE_ENCRYPTION_KEY=<32-byte base64, AES-GCM master key>
DIVINE_WEB_URL=http://localhost:5173
DIVINE_API_URL=http://localhost:8000
DIVINE_S3_ENDPOINT=http://minio:9000
DIVINE_S3_BUCKET=divine-runs
DIVINE_S3_ACCESS_KEY=minioadmin
DIVINE_S3_SECRET_KEY=minioadmin
```

**层级开关（可选，默认 ZERO）：**

```env
DIVINE_LLM_PROVIDER=none           # none | anthropic | openai | gemini | groq | openrouter |
                                    # ollama | llamacpp | vllm | lmstudio | azure | bedrock | vertex | deepseek
DIVINE_LLM_API_KEY=
DIVINE_LLM_MODEL=                  # example: claude-sonnet-4-5, gpt-4o, ollama/llama3.1
DIVINE_LLM_BASE_URL=               # for self-hosted / OpenAI-compatible
```

> `DIVINE_EMBEDDINGS_BACKEND` / `DIVINE_EMBEDDINGS_MODEL` 已不存在 —— 持久化文档 embedding 在迁移 0045 中移除，语义测试用例检索按需生成 embedding（见 CAPABILITY_TIERS.md §5）。

**各集成可选：**

```env
DIVINE_JIRA_HOST=
DIVINE_JIRA_EMAIL=
DIVINE_JIRA_TOKEN=
DIVINE_LINEAR_API_KEY=
DIVINE_SLACK_WEBHOOK_URL=
DIVINE_GITHUB_APP_ID=
DIVINE_GITHUB_PRIVATE_KEY=
DIVINE_OAUTH_GOOGLE_CLIENT_ID=
DIVINE_OAUTH_GOOGLE_CLIENT_SECRET=
DIVINE_OAUTH_GITHUB_CLIENT_ID=
DIVINE_OAUTH_GITHUB_CLIENT_SECRET=
DIVINE_SENTRY_DSN=
DIVINE_LANGFUSE_PUBLIC_KEY=
DIVINE_LANGFUSE_SECRET_KEY=
DIVINE_LANGFUSE_HOST=
DIVINE_OTLP_ENDPOINT=
```

`.env.example` 纳入版本控制；把它复制为本地 `.env`，不要提交它。生产环境走 Docker/Helm secret，**绝不**放进仓库。

---

## 6. 本地开发

```bash
# One-time setup
uv sync                                # install Python deps for all workspace packages
pnpm install                           # install JS deps for apps/web
cp .env.example .env                   # default ZERO tier
docker compose -f infra/docker/docker-compose.yml up -d postgres redis minio
make migrate                           # alembic upgrade head
make seed                              # python -m divine_db.seed

# Every day
make dev                               # API (:4000) + web (:3000) + runner together
# or individually: make dev-api / dev-web / dev-runner
```

默认端口映射：

| 服务 | 端口 |
|---------|------|
| web（Vite dev） | 3000 |
| api（Uvicorn） | 4000 |
| Postgres | 5432 |
| Redis | 6379 |
| MinIO API | 9000 |
| MinIO Console | 9001 |

---

## 7. 生产部署

支持 3 种模式（compose / standalone / Helm）。分步细节 + `values.yaml` schema：[DEPLOYMENT.md](./DEPLOYMENT.md)。

---

## 8. CI/CD

GitHub Actions 工作流位于 `.github/workflows/`：

| 工作流 | 触发 | 动作 |
|----------|---------|------|
| `lint.yml` | PR | `ruff check`、`ruff format --check`、`pnpm lint` |
| `typecheck.yml` | PR | `mypy packages apps`、`pnpm --filter web typecheck`（tsc） |
| `test.yml` | PR | `pytest -q`（api + runner + packages）、`pnpm --filter web test`（vitest） |
| `e2e.yml` | PR | 在 ZERO 模式下运行 Divine 冒烟测试集（dogfood） |
| `build-images.yml` | 推送到 `main` + 打 tag | 构建并推送 3 个镜像（`divine-api`、`divine-runner`、`divine-web`）到 ghcr.io |
| `eval.yml` | 每周定时 | 针对固定的服务商矩阵运行 `packages/agent/evals/` |
| `helm-release.yml` | 打 `v*` tag | 打包并推送 chart 到 OCI registry |

---

## 9. 可观测性

| 层 | 工具 |
|-------|------|
| 链路追踪 | OpenTelemetry SDK → OTLP exporter（Tempo / Jaeger / Honeycomb —— 由用户选择） |
| 日志 | `structlog` JSON → stdout → 容器运行时聚合 |
| 指标 | `prometheus-fastapi-instrumentator` → `/metrics` 端点 |
| 错误 | Sentry（web + api + runner）—— 通过 `DIVINE_SENTRY_DSN` 选择性启用 |
| LLM 追踪 | Langfuse 自托管（选择性启用） |
| 可用性监控 | 外部（BetterStack / Uptime Kuma），每 30 秒 ping `/health` |

**自定义指标（Prometheus）：**

- `divine_runs_started_total{env,source,tier}`
- `divine_runs_duration_seconds{outcome}`
- `divine_runs_queue_depth`（gauge，runner HPA 使用）
- `divine_agent_generation_seconds{source,provider,model}`
- `divine_agent_cost_usd_total{workspace,provider,model}`
- `divine_mcp_session_starts_total{provider}`
- `divine_mcp_call_seconds{provider,tool}`
- `divine_defects_auto_filed_total{severity,tracker}`
- `divine_capability_tier{tier}`（带标签的 gauge，1 表示激活）

---

## 10. 安全

- TLS 在 ingress 终结（nginx / Traefik / 云负载均衡）
- 密钥走 Docker secret / k8s Secret / external secret operator —— **绝不**放进仓库
- LLM API Key 以**加密形式（AES-GCM，从 `DIVINE_ENCRYPTION_KEY` 做 HKDF 密钥派生）**存储于 `llm_config.api_key_ciphertext`
- 用户密码走 FastAPI-Users（默认 argon2）
- API token 在 DB 中以 argon2 哈希存储
- WebSocket 认证在握手时通过 Bearer token（查询参数或请求头）
- CSP 头默认：`default-src 'self'; img-src 'self' data:; connect-src 'self' <api_url> <ws_url>`
- 限流：`slowapi` 按 IP + 工作区级限流器（按层级乘系数）
- 入站 webhook 的 HMAC 校验（GitHub/GitLab/Jira）—— 每个集成独立密钥
- 审计日志覆盖：登录、集成连接/断开、LLM 配置轮换、测试用例删除、缺陷关闭、自主度变更

---

## 11. 能力层级解析器

实现于 `packages/core/capabilities.py`。算法：

1. 进程启动时读取 `DIVINE_LLM_PROVIDER` 环境变量。
2. 把服务商映射到层级：
   - `none` / 未设置 → **ZERO**
   - `ollama` / `llamacpp` / `vllm` / `lmstudio` → **LOCAL**
   - 其他全部（云 SaaS）→ **CLOUD**
3. 校验组合（例如云服务商需要 API Key，Bedrock/Vertex IAM 除外）。
4. 把结果缓存到内存，并通过 `GET /capabilities` 暴露。
5. 前端在启动时拉取一次，存入 Zustand 的 `useCapabilities()`。

> 原步骤「独立解析 `DIVINE_EMBEDDINGS_BACKEND`」已移除 —— 该环境变量不复存在（embedding 不再是环境开关；见 CAPABILITY_TIERS.md §5）。

工作区级覆盖（通过 DB 中存储的 `LLMConfig`）通过重载信号处理 —— 配置变更后重启 `api` + `runner`。

完整规范：[CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)。

---

## 12. 如何新增依赖

| 技术栈 | 工具 | 做法 |
|-------|------|-----|
| Python | `uv` | 在相关包中执行 `uv add <pkg>`，提交 `pyproject.toml` + `uv.lock` |
| 前端 | `pnpm` | `pnpm --filter web add <pkg>`，提交 `package.json` + `pnpm-lock.yaml` |

PR 要求：

1. 在 PR 描述中**论证**：为什么需要、已考虑过的替代方案、许可证检查。
2. 若该依赖属于战略性（例如替换编排器），更新本文档第 3 节的表格。
3. 前端打包体积影响：`pnpm --filter web build && pnpm --filter web analyze`。
4. 需维护者批准 —— 新依赖**不允许 auto-merge**。
5. 若该依赖涉及加密 / 认证，在 `docs/SECURITY.md`（待定）中补一条记录。

---

## 13. 交叉引用

- 层级规范 → [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)
- 部署细节 → [DEPLOYMENT.md](./DEPLOYMENT.md)
- 自主度级别 → [AUTONOMY.md](./AUTONOMY.md)
- MCP 插件 → [MCP_PLUGINS.md](./MCP_PLUGINS.md)
- 生成器 → [GENERATORS.md](./GENERATORS.md)
