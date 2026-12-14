# 故障排查

> ✅ 针对当前 `main` 维护。覆盖 MCP 服务器（`npx @kline/divine-mcp` /
> `uvx`）、黑盒引擎，以及自托管平台。

## MCP 服务器

**`npx -y @kline/divine-mcp` 退出并报 "needs Python >= 3.11"**
npm 包只是一个启动器；服务器是打包进去的 Python（仅用标准库）。
请安装 Python ≥ 3.11，或让启动器指向某个解释器：
`DIVINE_PYTHON=/usr/local/bin/python3.12 npx -y @kline/divine-mcp`.

**服务器已启动，但智能体看不到任何工具**
手动验证握手：

```bash
printf '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n' | npx -y @kline/divine-mcp
```

应当看到一个 `serverInfo` 响应和一个包含 21 个工具的列表。如果 IDE 仍然什么都不显示，
请重启 MCP 连接——多数 IDE 会按会话缓存工具列表。

**结果没有出现在 Divine Web UI 中**
发布需要在 MCP 服务器的 `env` 中提供 `DIVINE_API_URL` + `DIVINE_API_KEY`
（见 README 里的 `.mcp.json` 示例）。设置好之后，黑盒执行阶段会自动发布，
发布失败时会**显式报错**——如果执行静默通过，说明环境变量缺失。另外请确认你在
Web 侧边栏中查看的是正确的**项目**：黑盒会按目标主机名自动创建项目（例如
`myapp-example-com`）。

**`no active LLM configured for this workspace`（409）**
由 PRD 驱动的规划与 LLM 代码生成，都经由服务器的 `/llm/complete`
代理转发。在 `Settings → LLM` 中配置一个服务商（必须显示为 **Active**）——
点击 *Remove* 会把它停用，此后所有 LLM 功能都会静默降级为
确定性基线。

## 黑盒引擎

**`discovered 0 route(s)` / `target unreachable: Timeout`**
导航使用 `domcontentloaded` 加一段短暂的稳定等待，但目标必须在 20 秒内
响应。请检查运行 MCP 服务器的那台机器能否访问该 URL
（VPN、localhost 与容器网络的区别）。

**SPA 上只发现了少量路由**
爬虫只跟随 `<a href="/...">` 链接。只能通过 JS `navigate()` 调用
（带 onClick 路由的按钮）到达的路由目前不会被发现——
请把它们加入 `divine.config.json` 中的 `ui.crawl.include`。

**未识别到登录**
检测是启发式的（密码字段 + 类用户名字段 + 提交按钮）。如果你的表单结构
不寻常，请把定位器固定下来：

```json
"selectors": { "loginUsername": "#user", "loginPassword": "#pass", "loginSubmit": "button.login" }
```

**测试点到了破坏性控件**
正常情况下不会：safeMode（默认开启）会拦截删除/登出/计费/支付类
控件，并且在 `testGeneration.allowMutation` 为 true 之前从不提交已填写的表单。
如果有控件漏过去了，请带上 DOM 片段提一个 issue——拒绝列表位于
`blackbox/detector.py`。

## 平台（Docker Compose）

**Web 能打开，但登录返回 500**
vite/nginx 代理无法访问 API。`docker compose ps` 看 `api` 是否在运行？
`docker compose logs api --tail 50` 通常会显示数据库连接错误
（`role "divine" does not exist` → 你的 `DIVINE_DATABASE_URL` 指向了
错误的 Postgres）。

**API 启动时卡住**
通常是某个被终止的客户端留下了卡住的 Postgres 锁。检查
`pg_stat_activity`；终止超过几分钟的 `idle in transaction` 会话。

**执行详情页缺少视频/截图**
API 需要对象存储凭据（`.env` 中的 `DIVINE_S3_*`）。产物是**经 API** 上传的——
MCP 客户端永远不需要 S3 凭据。

**生命周期中的发布超时**
数 MB 的视频传到远端对象存储可能超过默认 HTTP 超时；SDK 为发布流程
预留了 180 秒。如果仍然超时，请检查 MinIO/S3 的延迟。

## CI

**`pytest` 把我的数据清空了**
`apps/api/tests` 会重置它指向的数据库（TRUNCATE）——绝不要把
`DIVINE_DATABASE_URL` 指向你关心数据的数据库。CI 使用一次性的
Postgres/Redis 服务；本地也请照此处理。

仍然卡住？带上日志提一个 issue：
<https://github.com/kline6/ai-raunjianceshi/issues>
