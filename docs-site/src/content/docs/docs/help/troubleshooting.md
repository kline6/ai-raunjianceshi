---
title: 故障排查
description: 最常见 Divine 问题的修复方式，从 IDE 中找不到 MCP 服务器，到执行卡住、产物缺失和登录报错。
---

请按问题出现的位置找到对应小节：IDE、MCP 服务器、黑盒引擎，
还是自托管平台。如果这里都帮不上忙，请带上日志到
[github.com/kline6/ai-raunjianceshi/issues](https://github.com/kline6/ai-raunjianceshi/issues) 开一个 issue。

## MCP 服务器

### 服务器没有出现在我的 IDE 中

1. **重启 IDE（或它的 MCP 连接）。** 多数 IDE 按会话缓存工具列表；刚安装的服务器
   往往在你重启之前一直不可见。
2. **检查配置条目是否存在。** 对 Claude Code 是 `./.mcp.json`（项目级）
   或 `~/.claude.json`；对 Cursor 是 `~/.cursor/mcp.json`。
   `npx -y @kline/divine-mcp doctor` 会检查每个已知客户端的配置目标，
   并告诉你哪些已有 Divine 条目。
3. **检查运行时。** 启动器需要 Node.js >= 18；服务器本身需要 `PATH` 上有
   Python >= 3.11。执行 `node --version` 和 `python3 --version`。
4. **手工测试握手：**

```bash
printf '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n' | npx -y @kline/divine-mcp
```

你应当看到一个 `serverInfo` 响应，随后是工具列表。如果这样能通
但 IDE 里什么都没有，问题在 IDE 配置，不在服务器。

### Codex 显示 `Auth: Unsupported`

这对 Divine 是预期行为。Codex 用 `Auth` 列表示由远程 HTTP/OAuth MCP
传输负责的认证；Divine 通过 stdio 在本地运行，
并通过自己的进程环境接收 `DIVINE_API_KEY`。如果 Divine
行是 `enabled` 且其工具已列出，连接就是正常的。用
`codex mcp get divine` 确认传输方式、命令和被掩码的环境变量名。

Claude Code 在你批准项目的 `.mcp.json` 之前，可能把项目级服务器显示为
`Pending approval`。Antigravity 在它的 `mcp_config.json` 变更后
需要在 Settings、Customizations 中刷新。这两种状态都不表示
Divine 协议出错。

### 提示 "needs Python >= 3.11" 或 "failed to start python"

npm 包只是启动器；服务器是随包分发的 Python。请安装 Python 3.11+，或让
启动器指向特定的解释器：

```bash
DIVINE_PYTHON=/usr/local/bin/python3.12 npx -y @kline/divine-mcp
```

在 `python` 解析到 Python 2 或过旧 3.x 的系统上，
显式设置 `DIVINE_PYTHON` 是可靠的修复方式。

### 服务器因凭据错误立即退出

服务器在启动时通过调用 `GET /api/v1/api-keys/whoami` 校验 `DIVINE_API_URL` 与
`DIVINE_API_KEY`，当它们缺失、被拒绝（HTTP 错误）或 URL 不可达时
拒绝启动。请在 MCP 条目的 `env` 块中设置这两项，并在 Web UI
（Settings、API keys）中核对 key。参见[环境变量](/docs/reference/environment/)。

### 结果没有出现在 Web UI 中

- 发布需要 MCP 服务器环境中有 `DIVINE_API_URL` 和 `DIVINE_API_KEY`。
  两者设置后黑盒执行阶段会自动发布，发布失败时
  会明确报错。
- 确认你在看正确的**项目**：未配置 project id 时，黑盒发布会
  按目标主机名创建或复用一个项目（例如 `myapp-example-com`）。
- 过期的 `publish.projectId` 会故意让发布失败（不插入任何内容）。
  修正该 id，或用显式的 `recreate_project` 选项重跑。参见
  [MCP 工具参考](/docs/reference/mcp-tools/)。

### 报 "no active LLM configured for this workspace"（409）

PRD 驱动的计划与 LLM 代码生成会经过服务器的 LLM 代理，它需要你的
API key 所属工作区在 Settings、LLM 中有一个 **Active** 服务商。
移除服务商会静默地把每项 LLM 功能降级为确定性
基线。参见 [LLM 配置](/docs/guides/llm-setup/)。

## 黑盒引擎

### 报 "discovered 0 route(s)" 或 "target unreachable: Timeout"

目标必须在 20 秒内响应，且从运行 MCP 服务器的机器上访问。
检查 VPN，并记住容器内部的 `localhost` 不是你宿主机的
`localhost`。

### SPA 上只发现少量路由

爬取器只跟随 `<a href>` 链接。只能通过 JavaScript `navigate()` 调用
到达的路由不会被发现；请把它们显式加入
`divine.config.json` 中的 `ui.crawl.include`。参见[配置](/docs/reference/configuration/)。

### 未探测到登录

探测是启发式的（一个密码字段、一个类用户名输入、一个提交控件）。
对不寻常的表单，在配置中固定定位器：

```json
"selectors": {
  "loginUsername": "#user",
  "loginPassword": "#pass",
  "loginSubmit": "button.login"
}
```

## 平台（Docker Compose）

### Web 能加载但登录返回 500

Web 代理无法连到 API，或者 API 无法连到数据库。检查
`docker compose ps`（`api` 起来了吗？）以及 `docker compose logs api --tail 50`。
类似 `role "divine" does not exist` 的消息意味着 `DIVINE_DATABASE_URL`
指向了错误的 Postgres。

### API 在启动时挂住

通常是某个被终止的客户端留下的 Postgres 锁。检查 `pg_stat_activity`，
并终止持续几分钟以上的 `idle in transaction` 会话。

### 某次执行一直停在 QUEUED

执行由 `runner` 服务负责，而不是 API。当一次执行始终不离开 QUEUED 时：

1. `docker compose ps`：`runner` 容器在运行吗？
2. `docker compose logs runner --tail 50`：查找 Redis 连接错误；worker 与 API
   必须指向同一个 `DIVINE_REDIS_URL`。
3. 检查并发是否饱和：`DIVINE_RUNNER_CONCURRENCY`（默认 4）限制并行任务数，
   `DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE` 限制每个工作区的 MCP 会话数。
   长时间运行的任务可能把后面的一切都排在它后面。

### 执行器无法访问我的应用

执行器在自己的容器里运行，因此配置为 `http://localhost:3000` 的测试目标
指向的是执行器容器本身，不是你的机器。请使用执行器能解析的主机名：
同一服务栈中的服务用 compose 服务名，宿主机上运行的应用用
`host.docker.internal`。

### 执行详情页上视频或截图缺失

产物上传需要可用的对象存储凭据（`.env` 中的 `DIVINE_S3_*`）。产物通过
API 上传；MCP 客户端本身从不需要 S3 凭据。请在
`docker compose logs api` 中查看上传错误，并确认 MinIO（或你的 S3）可达。
参见[产物证据](/docs/concepts/evidence/)。

### 大视频发布超时

把数 MB 的视频传到远程对象存储可能超过默认 HTTP 超时。SDK 为
发布留了 180 秒；如果仍然触到上限，请排查 MinIO/S3 的延迟。

## 鉴权

- **全新安装后无法登录。** 请在首次启动前于 `.env` 中设置 `DIVINE_SUPERADMIN_EMAIL`
  和 `DIVINE_SUPERADMIN_PASSWORD`；当不存在任何用户时，该账号会被
  幂等地创建。此后入驻仅限邀请（Settings，通过链接邀请）。
- **REST API 返回 401。** bearer token 缺失或已过期，或者 API key 已被吊销。
  用 `GET /api/v1/api-keys/whoami` 校验 key。参见 [API 参考](/docs/reference/api/)。
- **HTTPS 之后会话丢失。** 通过 TLS 提供服务时设置 `DIVINE_COOKIE_SECURE=true`。

## 日志在哪里

| 内容 | 位置 |
|---|---|
| API / 执行器 / Web 服务日志 | `docker compose logs <service>`（例如 `api`、`runner`、`web`） |
| 实时执行状态与步骤日志 | Web UI 的执行详情页（WebSocket），或 `GET /api/v1/runs/{run_id}/logs` |
| 生命周期与黑盒输出 | 与你的 `divine.config.json` 同级的 `divine-output/`（报告、发现 JSON、产物证据） |
| MCP 服务器诊断 | MCP 进程的 stderr；多数 IDE 会在其 MCP/输出面板中显示 |

:::tip
`apps/api/tests` 会清空它所指向的数据库。本地运行测试集时，
永远不要把 `DIVINE_DATABASE_URL` 指向你在意的数据。
:::
