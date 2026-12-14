# MCP 插件 —— 通用测试插件层

> 交叉引用：[API.md](./API.md)、[DATA_MODEL.md](./DATA_MODEL.md)、[GENERATORS.md](./GENERATORS.md)、[AI_AGENT.md](./AI_AGENT.md)、[ARCHITECTURE.md](./ARCHITECTURE.md)、[DEPLOYMENT.md](./DEPLOYMENT.md)。

> ⚠️ **部分完成。** 已构建的内置服务商：`playwright`、`api-http`、`postgres`、`graphql`、`mysql`、`mongo`、`kubernetes` 与 `grpc`，另有面向 pytest 和 Vitest/Jest 的生命周期本地 `divine.whitebox.v1` 适配器。M14 增加桌面套件：`slint-mcp` 与 `tauri-mcp` **已构建并以进程内方式内置**；`computer-use-mcp` 与 `electron-mcp` **仅有配置** —— 它们所指的二进制文件在本仓库中不存在（见 [DESKTOP_TESTING.md](./DESKTOP_TESTING.md)）。已文档化但未构建：`browser-use`/`appium`/`jira`/`github`（后续里程碑）。见 [ROADMAP.md](./ROADMAP.md)。

---

## 1. 概念

**MCP（Model Context Protocol）** 是源自 Anthropic 的开放标准，用于把 LLM 与运行时连接到带类型的（typed）外部工具。它支持多服务商、多传输方式，且与语言无关。在 Divine 中，MCP **不是**浏览器自动化的附属层 —— 它是**面向所有测试的一等插件层**。

Divine 仅在工作区拥有已校验的活跃 LLM 时才启动 MCP。客户端
只持有 `DIVINE_API_URL` 与 `DIVINE_API_KEY`；模型凭据留在服务端
加密存储，补全走 `/api/v1/llm/complete`。不支持 MCP sampling。

关键含义：

- **每个触及外部系统的步骤都经由 MCP 服务端完成。** 浏览器点击、API 请求、DB 查询、K8s 断言、gRPC 调用 —— 全部流经一个带类型的工具。
- **MCP 服务端是一等公民。** 它们出现在 UI（Integrations → MCP Servers）、DB（`mcp_providers` 表）、API（`/mcp/providers/*`）以及每个步骤行（`step.mcp_provider`）中。
- **每个 MCP 服务端暴露带类型的工具**，可在运行时通过标准 `tools/list` MCP 方法发现。Divine 会持久化已发现的目录，从而生成器、智能体与 UI 工具浏览器都能探查有哪些可用能力。
- **按步骤的 `mcp_provider` 字段** —— 单个测试用例可以混合浏览器、API、DB、gRPC、K8s 与基础设施步骤。正是这一决定性的能力，使 Divine **不被锁定在浏览器与 API 两类界面**。
- **MCP 与服务商无关。** Divine 使用官方 `mcp` Python SDK，因此任何 MCP 服务端（Anthropic 构建的、社区的，或用户自写的）都无需改代码即可工作。

标语（出自备忘）：_"MCP-native testing platform."_ 通用 MCP 插件是与矩阵中所有竞争者的标志性差异点。

---

## 2. 架构

MCP 层位于独立的 Python 包中，由智能体（`packages/agent`）与确定性执行器（`packages/runner`）共同消费。更大的全貌见 [ARCHITECTURE.md](./ARCHITECTURE.md)。

### 2.1 包布局

```
packages/mcp/
├── pyproject.toml
└── divine_mcp/
    ├── __init__.py
    ├── registry.py         # provider catalog, health, discovery cache
    ├── client.py           # session manager, transport (stdio/sse/ws)
    ├── routing.py          # default routing table per target_kind
    ├── invoker.py          # invoke tool with retry, telemetry, artifacts
    ├── pool.py             # connection pool, lifecycle, idle TTL eviction
    ├── providers/          # bundled provider configs (built into image)
    │   ├── playwright.py
    │   ├── browser_use.py
    │   ├── api_http.py     # generic HTTP MCP (built-in, in-process)
    │   ├── postgres.py
    │   ├── mysql.py
    │   ├── mongo.py
    │   ├── graphql.py
    │   ├── grpc.py
    │   ├── kubernetes.py
    │   ├── appium.py
    │   └── computer_use.py
    └── plugins/            # user-registered providers
                            # (loaded from mcp_providers table at startup)
```

### 2.2 模块职责

| 模块 | 职责 |
|--------|----------------|
| `registry.py` | 加载内置与 DB 支撑的服务商。暴露 `get_provider(name)`、`list_providers()`、`discover_tools(provider)`。缓存已发现的工具目录。 |
| `client.py` | 包装 `mcp` Python SDK。掌管传输方式：stdio（子进程）、SSE（httpx）、WebSocket（websockets）。处理握手 + initialize。 |
| `routing.py` | 解析 `(target_kind, workspace) → provider`。先查工作区覆盖，再查全局默认表。 |
| `invoker.py` | 单一入口 `invoke(provider, tool, args, ctx)`。重试策略、超时、span 上报、产物捕获、Redis pub/sub 流式输出。 |
| `pool.py` | 按服务商的连接池。惰性启动、复用 N 次请求、空闲 TTL、销毁。强制按工作区的并发上限。 |
| `providers/*.py` | 内置 MCP 服务端的声明式配置（command、args、env、默认工具目录提示、鉴权形态）。 |
| `plugins/*.py` | 启动时从 `mcp_providers` 表热加载。用户注册的 MCP 在此成为一等公民。 |

### 2.3 连接生命周期

```
┌─────────────────────────────────────────────────────────────┐
│ invoker.invoke(provider="postgres-mcp", tool="query", ...)  │
└──────────────┬──────────────────────────────────────────────┘
               │
       ┌───────▼────────┐
       │ pool.acquire() │
       └───────┬────────┘
               │
        existing idle session?
         ┌─────┴─────┐
        yes          no
         │            │
         │     ┌──────▼───────┐
         │     │ spawn process │  (transport-dependent)
         │     │  + handshake  │
         │     └──────┬───────┘
         │            │
         └─────┬──────┘
               │
       ┌───────▼────────┐
       │ session.call() │
       └───────┬────────┘
               │
       ┌───────▼────────┐
       │ pool.release() │
       └───────┬────────┘
               │
        idle_ttl exceeded?
         ┌─────┴─────┐
        yes          no
         │            │
   ┌─────▼─────┐      └─→ keep alive
   │ terminate │
   └───────────┘
```

默认值：惰性启动、最多复用 `max_sessions=4`、空闲 TTL `60s`、硬性 `spawn_timeout=10s`。

### 2.4 传输类型

| 传输方式 | 使用场景 | 机制 |
|-----------|-----------|-----------|
| **stdio** | 大多数服务商（基于 CLI 的 MCP 服务端）。默认。 | 子进程管道；JSON-RPC 以 stdin/stdout 分帧。 |
| **SSE** | 长期驻留的托管 MCP Web 服务端。 | HTTP + Server-Sent Events；`httpx` 客户端。 |
| **WebSocket** | 交互式 / 双向（computer-use、自定义）。 | `websockets` 客户端，全双工。 |

传输方式是按服务商配置的；同一服务商可声明一个回退传输。

---

## 3. 内置 MCP 服务商（v1.0）

这些服务商随 Divine 主镜像一起发布（见 [DEPLOYMENT.md](./DEPLOYMENT.md) § air-gapped）。它们在每个工作区中均已预注册。

| 名称 | 类别 | 传输 | 目标 | 使用场景 | 鉴权 |
|------|------|-----------|--------|----------|------|
| `playwright-mcp` | browser | stdio（`npx @playwright/mcp`） | FE_WEB | E2E Web 测试、浏览器录制后端 | none |
| `browser-use-mcp` | browser | stdio（`python -m browser_use.mcp`） | FE_WEB | AI 驱动的 Web 探索与语义爬取 | none（LLM 使用工作区的 LLMConfig） |
| `api-http-mcp` | http | in-process | BE_REST | 通用 HTTP 测试调用（REST、OpenAPI） | per-test（header / OAuth） |
| `postgres-mcp` | db | stdio | DATA | DB 不变量、造数、查询、事务性探针 | connection string |
| `mysql-mcp` | db | stdio | DATA | MySQL 不变量与造数 | connection string |
| `mongo-mcp` | db | stdio | DATA | Mongo 不变量与造数 | connection string |
| `graphql-mcp` | api | stdio | BE_GRAPHQL | GraphQL 查询 / 变更 / 订阅 | bearer |
| `grpc-mcp` | api | stdio | BE_GRPC | gRPC 一元 + 流式测试 | per-test（mTLS / metadata） |
| `kubernetes-mcp` | infra | stdio | INFRA | K8s 资源断言、端口转发、日志跟踪 | kubeconfig（挂载） |
| `appium-mcp` | mobile | stdio | FE_MOBILE | iOS / Android UI 测试 | appium server URL |
| `computer-use-mcp` | desktop | stdio（Anthropic computer-use） | FE_DESKTOP（v1.x 预览，v2 稳定） | 桌面应用测试 —— 屏幕级默认方案 | OS-level（VNC / X11 / Wayland） |
| `electron-mcp` | desktop | stdio | FE_DESKTOP | 通过 CDP DOM（Playwright `_electron`）测试 Electron 应用 | none |
| `slint-mcp` | desktop | **内置，进程内** | FE_DESKTOP | 通过可访问树测试 Slint 应用（可无头运行） | none |
| `tauri-mcp` | desktop | **内置，进程内** | FE_DESKTOP | 通过应用内提供的 W3C WebDriver 测试 Tauri 2 应用；截图 + MP4 录制 | ffmpeg（仅视频） |
| `jirac-mcp` | issue-tracker | stdio | EXTERNAL_TOOL | Jira 缺陷跟踪（登记缺陷、流转、评论、JQL 搜索） | cloud-token / DC PAT |
| `github-mcp` | issue-tracker | stdio | EXTERNAL_TOOL | GitHub Issues + 标签 + 评论 | github-app-installation-token / PAT |

> `api-http-mcp` 也能对二进制响应做断言：`Content-Type` 非文本的响应在信封中带 `body_base64`，`http.assert_pdf_text` 会提取 PDF 的文本（全部页面，或某个从 1 开始计数的 `page`），用于断言 `contains` 子串 / `matches` 正则。`contains` 检查前会归一化空白 —— 版面换行处 PDF 文本提取也会断行。扫描件/纯图片 PDF 没有文本层；这类请改用视觉断言。
>
> `api-http-mcp` **在进程内运行**（与执行器同一个 Python 进程）。它实现为带 stdio 传输的 MCP 服务端，但通过内部通道启动，零子进程开销。其他所有内置服务商都在进程外启动以获得隔离。
>
> `jirac-mcp` 取自 `divine/jira-commands@jira-mcp-v2.0.1` 内置；`github-mcp` 取自 `github/github-mcp-server@v1.1.2` 内置。二进制打包的 Dockerfile 范式见 `DEPLOYMENT.md §15`。

---

## 4. 默认路由表

每个 `target_kind` 解析到一个主 MCP，外加一个可选回退。当 `step.mcp_provider` 留空时，执行器查询此表。

| `target_kind` | 主 | 回退 |
|---------------|---------|----------|
| `BE_REST` | `api-http-mcp` | _none_ |
| `BE_GRAPHQL` | `graphql-mcp` | `api-http-mcp`（裸 POST） |
| `BE_GRPC` | `grpc-mcp` | _none_ |
| `FE_WEB` | `playwright-mcp` | `browser-use-mcp` |
| `FE_MOBILE` | `appium-mcp` | _none_ |
| `FE_DESKTOP` | `computer-use-mcp` | `electron-mcp` / `slint-mcp` / `tauri-mcp`（按步骤） |
| `DATA` | `postgres-mcp` | _需按工作区自行覆盖_ |
| `INFRA` | `kubernetes-mcp` | _none_ |
| `CUSTOM` | _需按步骤或工作区自行设置_ | _none_ |

### 4.1 工作区覆盖

工作区可以覆盖默认路由表。以 JSONB 存于 `workspaces.mcp_routing_overrides` 列（见 [DATA_MODEL.md](./DATA_MODEL.md)）。

```json
{
  "FE_WEB": {
    "primary": "browser-use-mcp",
    "fallback": "playwright-mcp"
  },
  "DATA": {
    "primary": "mysql-mcp",
    "fallback": null
  },
  "BE_REST": {
    "primary": "api-http-mcp",
    "fallback": "my-team-rest-mcp"
  }
}
```

空键或缺失的键回退到上面的全局表。保存时校验：每个被指名的服务商都必须存在且 `enabled=true`。

---

## 5. 自定义 MCP 注册

用户无需改代码即可注册自己的 MCP 服务端。

### 5.1 UI 流程

`Integrations → MCP Servers → "Add Custom MCP"` 打开一个模态框，包含：

| 字段 | 类型 | 说明 |
|-------|------|-------|
| `name` | text | URL 安全的 slug，按工作区唯一 |
| `kind` | text | 自由标签（例如 `payments`、`ml-eval`、`kafka`）—— 仅供说明 |
| `endpoint` | text | URL（用于 SSE/WS）或 shell 命令（用于 stdio） |
| `transport` | enum | `stdio` / `sse` / `ws` |
| `config_json` | JSON | 自由形态的服务商配置（环境变量、args、headers） |
| `secrets_json` | JSON | 静态加密，只写字段 |
| `is_default_for_targets` | list | 可选的 `target_kind` 值列表，用于自动路由到该服务商 |

### 5.2 API

以 REST 镜像 —— 完整 schema 见 [API.md](./API.md) § MCP。

```
GET    /mcp/providers
POST   /mcp/providers
GET    /mcp/providers/:id
PATCH  /mcp/providers/:id
DELETE /mcp/providers/:id
POST   /mcp/providers/:id/health     # manual health re-check
POST   /mcp/providers/:id/discover   # re-run tools/list
POST   /mcp/providers/:id/invoke     # dev-mode only, role-gated
```

### 5.3 保存时校验

注册或编辑自定义 MCP 时，Divine 会：

1. 以指定的传输方式启动 / 连接。
2. 执行 MCP `initialize` 握手。
3. 调用标准 `tools/list` 方法。
4. 把发现的工具目录持久化到 `mcp_providers.config_json.tools`（每个工具的名称 + JSON schema）。
5. 标记 `health_status = ok`，并记录服务端返回的版本字符串。

任一步失败，注册即被拒绝并返回结构化错误。密钥永不写入日志。

---

## 6. 工具调用流程

当执行器（确定性步骤）或智能体（LangGraph 节点）需要调用工具时，流程为：

```
1. Resolve provider P:
   - if step.mcp_provider is set → use it
   - else → routing.resolve(workspace, step.target_kind) → primary
2. Acquire session S for P from pool (spawn if needed, see § 2.3).
3. If P.secrets is set:
     decrypt AES-GCM → inject into session env / handshake context
4. Build call:
     name = step.tool   (or tool inferred from step.code AST)
     args = step.arguments  (resolved against runtime context)
5. invoker.invoke(P, S, name, args, ctx):
     emit OTel span, start timer
     S.call_tool(name=name, arguments=args)
       → stream stdout/stderr → Redis pub/sub channel run:{run_id}:log
       → run:* channel fanned out to WebSocket subscribers
6. Capture artifacts:
     screenshots, HAR, logs → MinIO under runs/{run_id}/steps/{step_id}/
7. Return typed result (matches tool's JSON schema).
8. Telemetry:
     span attrs: provider, tool, duration_ms, outcome, error_code?
     metrics: mcp_invocations_total{provider,tool,outcome}
     audit row: actor, provider, tool, arg_hash, result_summary
9. Pool: mark session idle (or evict if exceeded ttl).
```

伪代码（Python）：

```python
# packages/mcp/divine_mcp/invoker.py

async def invoke(provider_name, tool, args, ctx) -> ToolResult:
    provider = registry.get(provider_name)
    if provider.health_status == "down":
        provider = routing.fallback_for(provider_name)
        if provider is None:
            raise McpProviderUnavailable(provider_name)

    async with pool.acquire(provider) as session:
        secrets = await secrets_store.decrypt(provider.secrets_json_encrypted)
        await session.ensure_context(secrets)

        with tracer.start_span("mcp.invoke") as span:
            span.set_attributes({
                "mcp.provider": provider.name, "mcp.tool": tool,
                "divine.run_id": ctx.run_id, "divine.step_id": ctx.step_id,
            })
            try:
                result = await session.call_tool(
                    name=tool, arguments=args,
                    on_progress=lambda c: redis.publish(f"run:{ctx.run_id}:log", c),
                )
                await artifacts.capture(ctx, result.artifacts)
                metrics.mcp_invocations_total.labels(
                    provider=provider.name, tool=tool, outcome="ok").inc()
                return result
            except McpError as e:
                span.record_exception(e)
                metrics.mcp_invocations_total.labels(
                    provider=provider.name, tool=tool, outcome="error").inc()
                raise
            finally:
                audit.log(actor=ctx.actor, provider=provider.name, tool=tool,
                          arg_hash=hash_args(args),
                          outcome=span.status.status_code.name)
```

---

## 7. 健康与监控

每个服务商暴露一个健康检查方法（统一契约：调用 `tools/list` 并在超时内断言至少返回 1 个工具）。

| 方面 | 默认值 |
|--------|---------|
| 探测间隔 | 60s 后台任务（每个服务商一个 ARQ 定时任务） |
| 探测超时 | 5s |
| 持久化到 | `mcp_providers.health_status` + `health_checked_at` |
| 状态值 | `ok` / `degraded`（延迟 >1s 或工具返回不完整）/ `down` |
| 自动禁用阈值 | `down` 持续 >5 分钟 → 从活跃路由中移除，回退项提升为主 |
| 广播 | WebSocket 事件 `mcp.provider.health`，载荷 `{provider, status, latency_ms}` |
| 恢复 | 禁用期间仍继续探测；首次 `ok` 即恢复路由 |

运维方也可订阅 Prometheus `/metrics` 端点：`mcp_provider_up{provider=…}`、`mcp_provider_probe_latency_ms{provider=…}`。

---

## 8. 连接池调优

按服务商的可调项（设在 `mcp_providers.config_json.pool`）：

| 键 | 默认值 | 说明 |
|-----|---------|-------|
| `max_sessions` | `4` | 该服务商的最大并发活跃会话数 |
| `idle_ttl` | `60s` | 空闲会话超过此时长即被驱逐 |
| `spawn_timeout` | `10s` | 握手时间的上限 |
| `max_requests_per_session` | `1000` | 调用 N 次后回收（内存卫生） |
| `kill_grace` | `3s` | 关闭时 SIGKILL 之前的 SIGTERM 宽限期 |

工作区级上限（默认值由 Helm values / `.env` 设定）：

```
DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE=16
DIVINE_MCP_QUEUE_TIMEOUT_SECONDS=30
```

达到工作区上限时，新的调用会在由 `asyncio.Condition` 串行化的公平 FIFO 队列上阻塞（见 `packages/mcp/src/divine_mcp/workspace_cap.py`）。等待超过 `DIVINE_MCP_QUEUE_TIMEOUT_SECONDS` 的请求会抛出 `McpPoolExhausted`（码 `MCP_POOL_EXHAUSTED`），并由执行器上报为 `reason=POOL_EXHAUSTED` 的步骤错误。

该上限强制在按服务商连接池*之上* —— 单个工作区内的跨服务商突发（例如造数 pg → 调 api → 驱动浏览器）共用一个天花板，因此失控的测试集无法同时占满每个服务商的连接池。

完整的并发环境变量矩阵与 Helm 覆盖见 [DEPLOYMENT.md § 4.5](./DEPLOYMENT.md)。

---

## 9. 安全模型

MCP 插件扩展了 Divine 的攻击面。安全模型是分层的。

### 9.1 隔离

- **内置 MCP 服务端以独立子进程运行**，隶属 Divine 服务账号。唯一的进程内例外（`api-http-mcp`）不承载任何用户提供的代码。
- **用户提供的 MCP 命令在可行范围内沙箱运行**：Helm 生产环境用 gVisor（`mcp.sandbox.runtimeClass: gvisor`），docker-compose 环境用 `firejail` profile。这是尽力而为。OSS 文档已警示：**信任你的 MCP 服务端** —— 它们以代码方式执行。
- 在 Kubernetes 中，MCP 进程可通过 `mcp-runner` deployment 放进独立 Pod，并按服务商强制 NetworkPolicy 出站白名单。

### 9.2 密钥

- 按服务商的密钥以 AES-GCM 加密内联存放在服务商行上（`mcp_providers.secrets_json_encrypted`，LargeBinary blob）。没有单独的 `encrypted_secrets` 表 —— 加密 blob 直接存在 `mcp_providers` 上。与 [DATA_MODEL.md](./DATA_MODEL.md) 的规范 schema 一致。
- 主密钥来自 `DIVINE_SECRET_KEY` 环境变量（Helm 中也可经 `extraEnv` 由 KMS 派生）。
- 密钥仅在调用时解密，仅在内存中，绝不记日志。
- UI 为只写 —— 保存之后，明文无法通过应用恢复。

### 9.3 审计

每次工具调用都会向 `audit_log` 写入一行：

```
actor_user_id | workspace_id | provider | tool | arg_hash (sha256) | outcome | duration_ms | run_id?
```

存储的是参数哈希（而非原始参数），以平衡可追溯性与 PII。合规要求完整载荷的环境可开启 `DIVINE_AUDIT_MCP_RAW=true` —— 会明确标记为 PII 敏感。

### 9.4 网络出站

配置中按服务商的 `network_policy` 块：

```json
{
  "network_policy": {
    "egress_allow": ["api.stripe.com:443", "10.0.0.0/8:*"],
    "egress_default": "deny"
  }
}
```

在 Helm 中渲染为 Kubernetes NetworkPolicy。在 docker-compose 中，通过 `iptables` init 容器强制（需显式开启）。

### 9.5 威胁模型

| 威胁 | 缓解措施 |
|--------|------------|
| 恶意用户提供的 MCP 窃取密钥 | 沙箱 + 按服务商出站白名单 + 密钥按服务商隔离（无法跨服务商访问密钥） |
| 借测试参数进行 MCP 命令注入 | 所有参数序列化为 JSON-RPC params；Divine 不做 shell 插值。参数校验是服务商的责任。 |
| MCP 冒名（对 SSE/WS 做 DNS / 主机名欺骗） | 提供时在 `config_json.tls.pinned_sha256` 固定 TLS 指纹 |
| 资源耗尽（fork 炸弹、OOM） | `max_sessions` + Helm 中的 cgroups 限制 + spawn_timeout |
| 长生命周期会话在内存中累积 PII | `max_requests_per_session` 定期回收 |
| 借容器逃逸提权 | gVisor runtimeClass + 非 root UID + 只读 rootfs |

---

## 10. 步骤级 MCP 用法示例

单字段 `step.mcp_provider` 解锁了异构用例。以下所有 YAML 示例都直接对应 `test_steps` 行（见 [DATA_MODEL.md](./DATA_MODEL.md)）。

### 10.1 纯 FE —— 登录冒烟

```yaml
case: User can sign in
steps:
  - { name: Open login, target_kind: FE_WEB, mcp_provider: playwright-mcp, tool: browser.navigate, arguments: { url: "{{base_url}}/login" } }
  - { name: Fill creds, mcp_provider: playwright-mcp, tool: browser.fill_form, arguments: { fields: { "#email": "{{user.email}}", "#password": "{{user.password}}" } } }
  - { name: Submit, mcp_provider: playwright-mcp, tool: browser.click, arguments: { selector: "button[type=submit]" } }
  - { name: Assert dashboard, mcp_provider: playwright-mcp, tool: browser.assert_text, arguments: { selector: "h1", contains: "Dashboard" } }
```

### 10.2 纯 BE —— 订单 API 契约

```yaml
case: Create order returns 201 with order id
steps:
  - name: POST /orders
    target_kind: BE_REST
    mcp_provider: api-http-mcp
    tool: http.request
    arguments: { method: POST, url: "{{api_base}}/orders", headers: { Authorization: "Bearer {{token}}" }, json: { sku: "BOOK-01", qty: 2 } }
    assertions:
      - status_eq: 201
      - { jsonpath: "$.order_id", matches: "^ord_[a-z0-9]{12}$" }
```

### 10.3 混合结账 E2E —— DB + API + 浏览器

```yaml
case: Checkout creates persisted order
steps:
  - name: Seed inventory
    target_kind: DATA
    mcp_provider: postgres-mcp
    tool: db.exec
    arguments: { sql: "INSERT INTO inventory (sku, qty) VALUES ('BOOK-01', 10) ON CONFLICT (sku) DO UPDATE SET qty=10;" }

  - name: Login (API)
    target_kind: BE_REST
    mcp_provider: api-http-mcp
    tool: http.request
    arguments: { method: POST, url: "{{api_base}}/auth/login", json: { email: "{{user.email}}", password: "{{user.password}}" } }
    capture: { token: "$.access_token" }

  - name: Walk through checkout (browser)
    target_kind: FE_WEB
    mcp_provider: playwright-mcp
    tool: browser.script
    arguments:
      script: |
        await page.goto('{{base_url}}/shop');
        await page.click('text=BOOK-01');
        await page.click('text=Checkout');
        await page.fill('#card', '4242424242424242');
        await page.click('text=Pay');

  - name: Verify order via API
    mcp_provider: api-http-mcp
    tool: http.request
    arguments: { method: GET, url: "{{api_base}}/orders?latest=true", headers: { Authorization: "Bearer {{token}}" } }
    assertions: [ { jsonpath: "$.items[0].sku", equals: "BOOK-01" } ]

  - name: Verify DB state
    mcp_provider: postgres-mcp
    tool: db.query
    arguments: { sql: "SELECT qty FROM inventory WHERE sku='BOOK-01';" }
    assertions: [ { row_eq: { qty: 9 } } ]
```

### 10.4 基础设施测试 —— K8s 副本数 + 端点探测

```yaml
case: Production deployment serves traffic
steps:
  - name: Assert deployment replicas
    target_kind: INFRA
    mcp_provider: kubernetes-mcp
    tool: k8s.get
    arguments: { kind: Deployment, namespace: prod, name: api }
    assertions: [ { jsonpath: "$.status.readyReplicas", gte: 3 } ]
  - name: Hit canary endpoint
    target_kind: BE_REST
    mcp_provider: api-http-mcp
    tool: http.request
    arguments: { method: GET, url: "https://api.example.com/_health" }
    assertions: [ { status_eq: 200 } ]
```

### 10.5 移动端 —— Appium 流程 + API 校验

```yaml
case: Mobile login + server-side session
steps:
  - { name: Launch app, target_kind: FE_MOBILE, mcp_provider: appium-mcp, tool: mobile.launch_app, arguments: { bundle_id: "com.example.app" } }
  - { name: Sign in, mcp_provider: appium-mcp, tool: mobile.type_text, arguments: { selector: "id=emailField", text: "{{user.email}}" } }
  - name: Verify server session
    target_kind: BE_REST
    mcp_provider: api-http-mcp
    tool: http.request
    arguments: { method: GET, url: "{{api_base}}/me", headers: { Authorization: "Bearer {{token}}" } }
    assertions: [ { jsonpath: "$.email", equals: "{{user.email}}" } ]
```

### 10.6 可打印文档 —— PDF 内容断言

校验一份生成的文档不需要浏览器：请求它并断言其文本层。
执行器把 `http.request` 的信封作为 `result` 喂给每条断言，
因此单个步骤即可覆盖状态、内容类型与正文。

```yaml
case: Report prints with the expected content
steps:
  - name: Preview carries the draft watermark
    target_kind: BE_REST
    mcp_provider: api-http-mcp
    tool: http.request
    arguments: { method: GET, url: "{{api_base}}/reports/{{report_id}}/print?draft=true", headers: { Authorization: "Bearer {{token}}" } }
    assertions:
      - { tool: http.assert_status, arguments: { equals: 200 } }
      - { tool: http.assert_header, arguments: { name: content-type, equals: "application/pdf" } }
      - { tool: http.assert_pdf_text, arguments: { contains: ["DRAFT"] } }

  - name: Final print carries the report body, not the watermark
    mcp_provider: api-http-mcp
    tool: http.request
    arguments: { method: GET, url: "{{api_base}}/reports/{{report_id}}/print", headers: { Authorization: "Bearer {{token}}" } }
    assertions:
      - { tool: http.assert_header, arguments: { name: content-disposition, equals: "attachment; filename=report.pdf" } }
      - { tool: http.assert_pdf_text, arguments: { page: 1, contains: ["Report No.", "Facility Data"], matches: "No\\.\\s*\\d+/\\d{4}" } }
```

第一个步骤持久化的 `TestStep.code` 就是同一个东西的 JSON
信封（DATA_MODEL.md §3.4）—— 这正是步骤编辑器所存储的内容：

```json
{
  "tool": "http.request",
  "arguments": { "method": "GET", "url": "{{api_base}}/reports/{{report_id}}/print?draft=true" },
  "assertions": [
    { "tool": "http.assert_status", "arguments": { "equals": 200 } },
    { "tool": "http.assert_pdf_text", "arguments": { "contains": ["DRAFT"] } }
  ]
}
```

当打印内容必须与库中数据一致时，再配一个 `postgres-mcp` 步骤，
在数据库中断言同样的值。

---

## 11. MCP 工具浏览器（UI 开发辅助）

MCP 工具浏览器是调试与探查服务商的集成中心。

导航：`Integrations → MCP Servers → <provider> → Tools tab`。

| 元素 | 行为 |
|---------|----------|
| 服务商列表 | 状态圆点（ok / degraded / down），内置服务商置顶，自定义在下 |
| **Tools** 页签 | 列出经 `tools/list` 发现的每个工具。可展开行显示 JSON schema（类 Zod 渲染）。 |
| **Try it** 表单 | 由工具输入 schema 自动生成的表单。用户填写后点击 "Invoke"。输出显示在下方：结果面板、stderr 面板、span trace 链接。 |
| **History** 子页签 | 该服务商在工作区内的最近 50 次调用，可筛选。 |
| **Config** 页签 | `config_json` 的只读视图；密钥字段仅显示 `••••`。 |

支撑 Try-it 表单的 API 端点：

```
POST /mcp/providers/:id/invoke
{
  "tool": "db.query",
  "arguments": { "sql": "SELECT 1;" }
}
```

**`/invoke` 的限制：**

- 仅当 `DIVINE_DEV_MODE=true` _或_ 调用者具有 `mcp_admin` 角色时可用。
- 按用户限速（默认 10/min）。
- 每次调用都以 `actor.invocation_source=tool_browser` 写入审计日志。
- 对标记为 `production` 的工作区永不执行，除非设置 `dev_invoke_in_prod=true` 标志。

---

## 12. 按测试用例 / 测试集的路由覆盖

优先级（从高到低）：

1. `step.mcp_provider` —— 按步骤显式指定。
2. 父测试集上的测试集级覆盖（`suites.mcp_routing_overrides`）。
3. 工作区级覆盖（`workspaces.mcp_routing_overrides`）。
4. § 4 的全局默认表。

### 12.1 批量替换

测试用例编辑器提供 "Re-route steps（重定向步骤）" 动作：

- 选择步骤（按当前 `mcp_provider` 或 `target_kind` 筛选）。
- 从自动补全中挑选新服务商。
- 预览受影响的步骤数。
- 确认 → 批量 UPDATE。

### 12.2 迁移助手

新 MCP 服务商注册后，后台任务（`mcp_migration_suggest`）会扫描既有用例并：

- 对每个当前服务商与新服务商的 `kind` 与 `target_kind` 匹配的步骤，生成一条**建议**。
- 建议以横幅呈现："12 existing steps could use `payments-mcp`. Review →"。
- 不做任何自动变更 —— 一律人工批准。

---

## 13. MCP 服务端版本管理

信任取决于可复现性。每次服务商注册都会钉住一个版本。

| 传输方式 | 版本钉住列 | 示例 |
|-----------|--------------------|---------|
| stdio（npm） | `mcp_providers.command_pin` | `npx @playwright/mcp@1.42.0` |
| stdio（镜像） | `mcp_providers.image_pin` | `ghcr.io/divine/postgres-mcp:0.7.1` |
| stdio（git） | `mcp_providers.git_ref` | `https://github.com/acme/mcp@v0.3.4` |
| SSE / WS | `version_header`（记录进 `mcp_providers.version_pin`） | 服务端在握手期间返回 `X-MCP-Version: 2.1.0`；予以记录 |

`command_pin`、`image_pin`、`version_pin` 与 `git_ref` 是 `mcp_providers` 上的一等列（在 [DATA_MODEL.md §4.3](./DATA_MODEL.md) 修正中加入）。此前它们存在 `config_json` 内；那**不再是**真值来源 —— 读取方必须查专用列。它们会出现在每次执行的元数据中，使 trace 在升级后仍可复现。

升级流程：

1. 把服务商克隆到 `staging` 工作区，提升钉住版本。
2. 重跑带 `mcp:<provider>` 标签的冒烟测试集。
3. 对已发现的工具目录（`tools/list`）做 diff，检查破坏性变更。
4. 把钉住版本提升到生产工作区。

---

## 14. 测试代码导出的反向路由

测试用例可导出到独立框架（`Playwright`、`Cypress`、`Selenium`）。非浏览器的 MCP 步骤在这些框架中没有直接对应物，因此 Divine 会生成**适配器辅助函数**。

映射表：

| MCP 服务商 | Playwright 导出 | Cypress 导出 | Selenium（JUnit）导出 |
|--------------|-------------------|----------------|--------------------------|
| `playwright-mcp` | 原生 `page.*` 调用 | `cy.*` 等价写法 | WebDriver API |
| `browser-use-mcp` | 回退为录制步骤（Playwright） | 回退为录制步骤（Cypress） | 回退为录制的 WebDriver 脚本 |
| `api-http-mcp` | `await request.fetch(...)`（Playwright APIRequestContext） | `cy.request(...)` | `OkHttpClient` 辅助类 |
| `postgres-mcp` | `import { Client } from 'pg'` 的 setup/teardown 辅助 | `cy.task('db:exec', ...)` + Node task 插件 | `@BeforeAll` JDBC 辅助 |
| `mysql-mcp` | `mysql2` 辅助 | `cy.task('db:exec', ...)` | JDBC 辅助 |
| `mongo-mcp` | `mongodb` 辅助 | `cy.task('mongo:exec', ...)` | Mongo Java Driver 辅助 |
| `graphql-mcp` | `graphql-request` | 带 GraphQL 体的 `cy.request` | OkHttp + 手写查询 |
| `grpc-mcp` | `@grpc/grpc-js` 辅助 | `cy.task('grpc:call', ...)` | grpc-java 辅助 |
| `kubernetes-mcp` | `@kubernetes/client-node` | `cy.task('kubectl', ...)` | `kubernetes-client/java` |
| `appium-mcp` | 不适用（导出被阻止） | 不适用 | Appium Java 客户端 |
| `computer-use-mcp` | 不适用（仅 v2） | 不适用 | 不适用 |

导出器会在生成的测试文件旁写出 `helpers/` 目录。步骤级注释保留原始 MCP 服务商名，以便往返转换。

完整导出器流水线见 [GENERATORS.md](./GENERATORS.md) § export。

---

## 15. 气隙部署

气隙（air-gap）是一等约束（见 [DEPLOYMENT.md](./DEPLOYMENT.md)）。

- **内置二进制**随 Divine 主容器镜像发布：
  - `playwright-mcp`（经构建期预热的 `npx` 缓存）
  - `browser-use-mcp`（Python 包随附内置）
  - `api-http-mcp`（进程内，无外部依赖）
  - `postgres-mcp`、`mysql-mcp`、`mongo-mcp`（二进制在镜像内钉住版本）
- 气隙模式下的**自定义 MCP** 必须来自**本地 OCI registry / 本地 npm registry**，由注册项的 `image_pin` 或 `command_pin` 引用。
- 正常运行期间**无出站调用**。发现（`tools/list`）是本地行为。工作区必须显式设置 `air_gapped=false` 才允许会回连外部的 MCP（例如配云端 LLM 的 `browser-use-mcp`）。
- **Helm 值** `mcp.airGapped: true`（默认 `false`）会强制一条 NetworkPolicy，丢弃 MCP Pod 除 DNS + Divine 内部服务之外的所有出站流量。

---

## 16. 白盒生命周期契约

`divine.whitebox.v1` 是本地生命周期所使用的框架中立能力契约。
其 MCP 工具为：

| 工具 | 用途 |
|---|---|
| `whitebox_discover_tests` | 探测 pytest、Vitest 或 Jest；返回原生目标、命令与覆盖率路径。 |
| `whitebox_run_tests` | 执行原生目标，产出常规的 strategy/plan/TC/results/report/TCM 产物。 |

命令是参数数组，绝不经过 shell。测试发现
会排除 VCS、virtualenv、依赖、构建与 `divine-output` 目录。
原生测试文件保留为 `TCxxx` 自动化源，而 coverage.py
与 Istanbul JSON 会被归一化以适配既有发布路径。见
[TESTING_APPROACHES.md](./TESTING_APPROACHES.md)。

---

## 17. 未来（v1.x 与 v2.x）

### v1.x

- **插件 SDK** —— Python 入口点 `divine.plugins.mcp`，用于以编程方式注册服务商。可作为 pip 包分发；启动时自动发现。
- **MCP 市场** —— 托管在 `mcp.divine.dev` 的精选注册表，完全可选，以静态 manifest JSON 提供。自部署者可自行镜像。
- **按需 npx 启动 MCP** —— 目前出于安全考虑要求预装。v1.x 增加可选的 `allow_npx_on_demand=true` 标志，并带签名校验。
- **MCP-as-code** —— 在用户仓库中检入 YAML/TOML 文件声明服务商，推送时同步进 DB（以 Git 为真值来源，而非 UI 点选）。

```yaml
# divine.mcp.yaml
version: 1
providers:
  - name: payments-mcp
    kind: payments
    transport: stdio
    command: "node ./mcp/payments/index.js"
    is_default_for_targets: []
    network_policy:
      egress_allow: ["api.stripe.com:443"]
```

### v1.x（M14 已交付）

- **桌面测试包** —— `computer-use-mcp`（屏幕级默认）、`electron-mcp`
  （CDP DOM）、`slint-mcp`（可访问树，可无头）。选择器驱动的步骤；
  二进制经 `command_pin` 解析，不随镜像发布。见
  [DESKTOP_TESTING.md](./DESKTOP_TESTING.md)。

### v2.x

- **`computer-use-mcp` 完整支持** —— 桌面应用测试 GA，带回放 + 录屏产物。
- **MCP 集群 / 单步骤多 MCP** —— 一个步骤可扇出到多个 MCP（例如并行断言 3 个分片的 DB 状态）。
- **MCP 能力协商** —— Divine 的分类器根据服务商公布的能力挑选 MCP，而不只看注册的 `kind`。
- **跨服务商的 MCP 追踪** —— 当一个 MCP 调用另一个 MCP 时保持分布式 trace 连续性（例如 `kubernetes-mcp` 经 `api-http-mcp` 触发一次探测）。

---

_MCP_PLUGINS.md 到此结束。智能体侧如何消费这些服务商，见 [AI_AGENT.md](./AI_AGENT.md) § tool wiring。相关 DB 表见 [DATA_MODEL.md](./DATA_MODEL.md) § `mcp_providers`。HTTP 契约细节见 [API.md](./API.md) § MCP endpoints。_
