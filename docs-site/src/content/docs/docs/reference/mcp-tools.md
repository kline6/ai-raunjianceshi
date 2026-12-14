---
title: MCP 工具参考
description: Divine MCP 服务器暴露的全部 22 个工具，含参数、返回信封，以及生命周期工具与黑盒工具的划分。
---

Divine MCP 服务器（`npx -y @kline/divine-mcp`，或 `python -m divine_lifecycle.mcp_server`）是一个 stdio 服务器，使用以换行分隔的 JSON-RPC 2.0（MCP 协议版本 `2024-11-05`）。它暴露 **22 个工具**，分为两组：

- **生命周期工具**（10 个）：对你拥有代码检出的项目做配置驱动的测试。每个工具都接受一个指向 [`divine.config.json`](/docs/reference/configuration/) 的 `config_path`。
- **黑盒工具**（12 个，含 `bootstrap_project`）：仅凭 URL 与测试凭据，对运行中的 Web 应用做无仓库测试。它们接受结构化关键字参数，而不只是一个配置路径。

安装与 IDE 接线：[安装 MCP 服务器](/docs/install/mcp-server/)。典型 agent 流程：[Agent 工作流](/docs/guides/agent-workflow/) 与 [黑盒测试](/docs/guides/blackbox-testing/)。

## 返回信封

每个工具都返回同一个结构化信封，序列化为 JSON 文本内容：

```json
{
  "success": true,
  "summary": "human-readable one-liner",
  "data": {},
  "artifacts": ["paths to files produced"],
  "errors": []
}
```

预期内的失败（配置错误、目标未就绪、缺少前置阶段）不会抛出异常；而是以 `success: false` 返回并填好 `errors`。当 `success` 为 false 时，MCP 响应还会设置 `isError`。

## 服务器启动凭据门禁

启动时服务器会检查 `DIVINE_API_URL` 与 `DIVINE_API_KEY`。两者都必须设置，且该 key 必须能在对应 URL 上通过 `GET /api/v1/api-keys/whoami` 鉴权，否则服务器拒绝启动。这个 key 固定了每个工具发布到哪个工作区与项目。参见 [环境变量](/docs/reference/environment/)。

## 生命周期工具

### 输入 schema

全部十个生命周期工具共用这份 schema。`config_path` 为必需（默认 `"divine.config.json"`）：

```json
{
  "type": "object",
  "properties": {
    "config_path": {
      "type": "string",
      "description": "Path to divine.config.json",
      "default": "divine.config.json"
    }
  },
  "required": ["config_path"]
}
```

三个执行类工具（`run_tests`、`run_backend_tests`、`run_frontend_tests`）额外接受：

| 参数 | 类型 | 默认值 | 说明（来自代码） |
|---|---|---|---|
| `recreate_project` | boolean | `false` | 「显式选择加入：当配置的 publish.projectId 已不存在、且修复找不到匹配时重建项目。没有这个标志时，过期的绑定会让执行直接 FAIL（不插入任何内容）。」 |

### analyze_project

> 静态分析目标项目；列出端点（后端）或页面（前端）。

在 `projectPath` 上运行 Express 分析器（后端模式）或 React 分析器（前端模式），不生成任何内容。在 `data` 中返回代码摘要（端点或页面），并给出类似 `analyzed backend: 12 endpoints` 的摘要。

### generate_test_cases

> 分析、构建 PRD + 测试计划，并导出可执行的测试文件。

只生成不执行。在 `data.cases` 中返回生成的用例以及（若存在）变更报告，并把 `prd.json`、`test_plan.json`、`code_summary.json` 与每个导出的测试文件列为产物。

### generate_backend_tests

> 生成后端（requests）测试文件。配置模式不是 backend 时报错。

`generate_test_cases` 的模式守卫包装：当配置声明了不同的模式时，以 `success: false` 与 `mode mismatch` 错误失败。

### generate_frontend_tests

> 生成前端（playwright）测试文件。配置模式不是 frontend 时报错。

对前端配置施加同样的模式守卫。

### run_backend_tests

> 完整后端生命周期：启动、等待就绪、执行、报告。带模式守卫。

运行完整生命周期（分析、生成、启动目标、就绪探测、执行、报告，可选发布）。接受 `recreate_project`。在 `data` 中返回执行摘要（总计、逐用例结果，以及执行过重跑时的 `retest` 块），并返回报告产物。

### run_frontend_tests

> 完整前端生命周期：启动、等待就绪、执行、报告。带模式守卫。

`run_backend_tests` 在前端侧的对应物，参数与返回结构相同。

### run_tests

> 按配置声明的模式运行完整生命周期。

与模式无关的完整执行。接受 `recreate_project`。返回结构与上面带模式守卫的执行工具相同。

### sync_tcm

> 报告 TCM 镜像（用例/执行计数 + 文件路径）。

读取本地 TCM 镜像文件。返回 `data.cases` 与 `data.runs` 计数，并把 `tcm_cases.json`、`tcm_runs.json` 的路径作为产物返回。

### generate_report

> 在不重跑的情况下再次提供上次执行的报告产物。

`reports/summary.json` 缺失时以 `no prior run found` 失败。否则把报告路径作为产物返回：`summary.md`、`summary.json`、`summary.html` 以及原始报告 markdown。

### get_failure_context

> 当执行报告了失败用例、并且你打算修代码时，随时调用它。返回上次执行失败的紧凑 markdown 包（错误 + 失败步骤 + 失败定位器附近的 DOM 摘录 + 错误/警告控制台 + 非 2xx 网络 + 产物证据链接），尺寸适配 agent 上下文窗口（<= 8 KB），因此你可以不手工翻看截图/录屏就完成诊断与修复。没有历史执行 -> 错误；执行无失败 -> 空上下文。

读取已存储的 `reports/summary.json`；绝不重跑。返回 `data.failure_context`（markdown 包）与 `data.failed_cases`。没有历史执行时失败；上次全绿时成功但上下文为空。参见 [失败上下文指南](/docs/guides/failure-context/)。

## 白盒工具

运行仓库自带的测试集（pytest、Vitest、Jest），并按普通用例与执行发布。两个工具都接受单个 `config_path` 参数，并读取 [`testing` 段](/docs/reference/configuration/#testing)。参见[白盒指南](/docs/guides/whitebox-testing/)。

### whitebox_discover_tests

> 列出将要运行的内容：框架、命令、测试目标、覆盖率文件——不执行任何东西。

从 `testing.framework` 或从仓库探测适配器（`pyproject.toml` / `pytest.ini` → pytest；`package.json` 中的 `vitest` 或 `jest` → 对应执行器）。探测不到时以 `no white-box adapter detected` 失败，而不是猜测。返回 `data.framework`、`data.command`、`data.targets` 与 `data.coverageFile`。

### whitebox_run_tests

> 执行仓库自带的测试并发布本次执行。

无论配置如何都强制 `approach: white-box`，直接执行每个发现的目标（不经过 shell），并通过常规摄取路径发布：每个原生测试对应一个用例并携带其源码，每个用例与结果都带 `testingApproach: WHITE_BOX`，覆盖率 JSON 作为产物上传，其归一化摘要存到执行记录上。

## 黑盒工具

黑盒引擎仅凭 URL 测试任意 Web 应用，不需要仓库访问。各工具通过保存在输出目录（默认 `divine-output/`）下的 JSON 状态文件串联，因此每个阶段也能在全新会话里独立调用：发现、建图、生成、执行、汇总。

### 输入 schema

所有黑盒工具（以及 `bootstrap_project`）共用一份 schema。每个属性都是可选的；各工具只读取自己需要的那些：

| 参数 | 类型 | 说明（来自代码） |
|---|---|---|
| `config_path` | string | 可选的 divine.config.json，含 `ui` 黑盒段 |
| `url` | string | 目标应用 URL（覆盖配置） |
| `username` | string | 测试凭据的用户名/邮箱 |
| `password` | string | 测试凭据的密码 |
| `max_routes` | integer | 爬取路由上限 |
| `page_url` | string | 路由或绝对 URL（仅 `blackbox_analyze_page`） |
| `project_path` | string | 配置向导使用的项目目录（`bootstrap_project`） |
| `timeout_sec` | integer | 等待用户提交向导的最长秒数（`bootstrap_project`） |
| `project_id` | string | 要发布进的 Divine 项目 id（`blackbox_publish_results`） |
| `recreate_project` | boolean | 显式选择加入：当配置或传入的项目 id 已不存在、且修复找不到匹配时重建项目（`blackbox_publish_results`）。不设置时，过期的绑定会让发布失败。 |
| `prd_file` | string | Markdown PRD 路径，用于经工作区 LLM 生成 PRD 驱动的语义计划（`blackbox_generate_playwright_tests`） |

每次调用的配置解析顺序：显式传入的 `config_path`（含 `ui` 段）优先；无配置的快捷路径只需裸的 `url` / `username` / `password` 参数。若既没有目标 URL 也没有配置，工具以 `no target: pass url=... or a config_path with ui.targetUrl/baseUrl` 失败。

### bootstrap_project

> 打开浏览器配置向导（目标 URL、凭据、爬取范围、可选的 markdown PRD 上传）；把 divine.config.json 写入项目并返回其路径。没有配置时先调用它。

参数：`project_path`（默认 `"."`）、`timeout_sec`（默认 `600`）。阻塞直到用户提交表单或超时。成功时 `data` 含向导结果，写入的配置路径即为产物；超时时以 `setup form was not submitted within <N>s` 失败。

### blackbox_discover_app

> 黑盒：打开应用 URL、检测并执行登录、爬取路由、采集产物证据、保存 discovery/graph/report JSON。不需要仓库。

完整发现流水线。保存 `discovery.json`、`interaction_graph.json` 与一份报告 JSON（全部列为产物）。`data` 是发现摘要（路由图、登录探测结果等）。爬取记录了错误时 `success` 为 false。

### blackbox_detect_login

> 黑盒：在目标上检测登录表单（用户名/密码/提交按钮定位器）：走启发式，不需要 data-testid。

分析登录页（来自 `ui.auth.loginUrl`，默认 `/login`），不提交凭据。`data.login` 保存检测到的定位器表达式，`data.pattern` 为页面分类；页面截图为产物。未找到表单时 `success` 为 false。

### blackbox_perform_login

> 黑盒：检测登录表单并用给定凭据真实登录；报告落地路由。

执行登录（爬取范围限制在登录页加落地页）。`data.login` 为检测到的表单，`data.probe` 为登录探测结果（含 `landed_route`）。`success` 与登录是否成功一致。

### blackbox_crawl_routes

> 黑盒：登录 + 安全 BFS 爬取；返回路由图（safeMode 会跳过破坏性链接）。

`blackbox_discover_app` 的偏数据别名。返回 `data.routeMap` 与 `data.skippedRoutes`。

### blackbox_analyze_page

> 黑盒：对单个页面分类（登录/仪表盘/列表/表单……）；返回其可交互元素 + 产物证据截图。

接受 `page_url`（路由或绝对 URL，默认 `/`）。`data` 是完整页面摘要（模式、输入框、按钮、链接、表格/表单/弹窗标记、定位器）；截图为产物。页面渲染为空白时 `success` 为 false。

### blackbox_build_interaction_graph

> 黑盒：从已保存的发现结果构建可序列化的交互图（页面/表单/表格/弹窗节点）。

需要先执行 `blackbox_discover_app`（否则以 `no discovery.json` 失败）。在 `data` 中返回图（`nodes`、`edges`）并写入 `interaction_graph.json`。

### blackbox_generate_playwright_tests

> 黑盒：依据已保存的发现结果，确定性地生成 Playwright 测试（冒烟/鉴权/导航/列表/表单）。

需要先前的发现结果。确定性基线总会生成；传入 `prd_file`（markdown）会通过工作区 LLM 追加 PRD 驱动的语义用例（需要 `DIVINE_API_URL` 与 `DIVINE_API_KEY`，以便服务器上的 LLM 代理可达）。在 `data.cases` 中返回用例清单（`id`、`title`、`file`），并把生成的测试文件作为产物返回。

### blackbox_run_playwright_tests

> 黑盒：执行生成的测试；逐用例结果 + 视频/截图产物证据。

需要先执行 `blackbox_generate_playwright_tests`（否则以 `no generated tests` 失败）。逐个执行生成的用例（每个测试 120 秒超时）并写入 `blackbox_results.json`。

:::note
本工具中发布不是可选项。当 `DIVINE_API_URL` 与 `DIVINE_API_KEY` 已设置时，它会自动调用 `blackbox_publish_results`，且发布失败会导致本工具失败：结果绝不允许悄悄留在本地。摘要会同时报告通过数与发布结果。
:::

### blackbox_collect_evidence

> 黑盒：为全部产物证据建索引（截图、录屏、trace、报告 JSON）。

扫描输出目录。`data` 列出 `screenshots`、`videos`、`traces` 与 `reports`；所有内容同时作为产物返回。参见[产物证据](/docs/concepts/evidence/)。

### blackbox_publish_results

> 把黑盒测试集与最近一次执行（视频/截图产物证据）发布进 Divine Web TCM。需要 project_id（或配置中的 publish.projectId）。

通过批量导入上传生成的用例（含步骤与自动化代码），并摄取最近一次执行及其逐步骤截图与视频产物。还接受一个 `suite_name` 关键字参数（处理函数层；未列入共享 schema）；默认测试集名称由目标主机推导。

项目绑定规则：

- 先校验配置的 `project_id`。有效 id 直接复用；可修复的 id 会被重新绑定（并写回配置文件）。
- 过期且无唯一匹配的 id 会**使发布失败**，返回 `data.projectBinding.status = "missing"` 且不插入任何内容；除非传入 `recreate_project`（或配置中设置了 `publish.recreateProject`）。
- 未配置项目时，服务器按目标主机推导的 slug 查找或创建项目（例如 `myapp-example-com`），随后把新生成的 id 固定回配置，使下次发布成为显式 id 的重测。

成功时 `data` 包含 `imported`、`run`、`projectBinding` 与 `staleCases`。

### blackbox_summarize_findings

> 黑盒：供 agent 推理的单份 JSON 摘要（路由图、缺陷候选、测试结果）。

需要先前的发现结果。把发现结果、交互图以及任何测试结果合并成一份报告。`data` 包含 `routesDiscovered` 与 `bugCandidates`；报告 JSON 为产物。

## 手工调用服务器

无需 IDE 即可验证握手与工具清单：

```bash
printf '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n' | npx -y @kline/divine-mcp
```

`initialize` 响应会报告 `serverInfo.name = "divine-lifecycle"`。工具调用使用标准的 `tools/call` 方法，参数为 `name` 与 `arguments`。
