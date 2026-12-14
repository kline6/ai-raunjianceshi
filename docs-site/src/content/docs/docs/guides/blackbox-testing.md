---
title: 基于 URL 的黑盒测试
description: 无需仓库访问权限即可测试任何正在运行的 Web 应用。从一个 URL 和测试凭据出发完成发现、爬取、生成并执行 Playwright 测试。
---

黑盒模式测试的是一个你能访问、但没有其代码的 Web 应用：一个
预发布 URL、一个第三方应用、一套遗留系统。一个 URL、测试凭据和一个
爬取范围就够了。该引擎通过独立的
`divine zero blackbox` CLI、`blackbox_*` MCP 工具以及配置驱动的
生命周期暴露出来。使用 MCP 需要已通过验证的工作区 LLM 和 Divine API key。

## 引擎做什么

1. 打开真实的 Chromium 并加载目标 URL。
2. 依据标签、占位符、`name`、
   `type`、`autocomplete`、ARIA 属性和按钮文本，启发式地检测登录表单。`data-testid` 只是
   选择器的第一优先级，从来不是必需条件。
3. 完成登录，校验重定向，并在失败时记录错误区域。
4. 以广度优先（BFS）爬取导航栏、侧边栏和菜单路由，并受上限约束（`maxDepth`、
   `maxRoutes`）。安全模式默认开启：删除、移除、登出、计费、
   支付、发布、审批类控件永远不会被跟随。
5. 对每个页面：截图、控制台错误、网络失败、空白或崩溃
   检测，以及模式分类（`login`、`dashboard`、`list`、
   `detail`、`form`、`modal`、`empty`、`error`、`forbidden`、`not_found`、
   `blank`）。
6. 构建可序列化的交互图（页面、表单、表格和模态框
   节点，带导航、提交和校验边）。
7. 基于发现到的定位器确定性地生成 Playwright 测试：
   应用加载、无严重控制台错误、登录成功与失败、登录后的落地
   页、导航冒烟、列表渲染、搜索筛选、
   分页、安全的空提交表单校验、模态框关闭。
8. 写入 `blackbox_report.json`，包含路由图、产物证据索引和 bug
   候选项。

## 快速开始：CLI

```bash
divine zero blackbox --url http://localhost:3000 \
    --username qa@example.com --password password123
```

这会运行完整流水线：发现、生成、执行、汇总。它打印
按阶段的摘要和一份 JSON 发现摘要，并在一切通过时以 `0` 退出，
否则以 `1` 退出。`divine zero ui` 是它的别名。完整命令面参见
[CLI 参考](/docs/reference/cli/)。

| 参数 | 含义 |
|------|---------|
| `--url` | 目标应用 URL |
| `--config` | 带 `ui` 段的 `divine.config.json`（`--url` 的替代方式） |
| `--username` / `--password` | 测试凭据 |
| `--max-routes` | 爬取路由上限（默认 30） |
| `--max-depth` | 爬取深度上限（默认 3） |
| `--headed` | 以有界面模式运行浏览器 |
| `--record-video` | 为生成的测试录制视频证据 |
| `--no-safe-mode` | 允许破坏性链接和操作（安全模式默认开启） |
| `--prd` | Markdown PRD 文件，用于通过工作区 LLM 做需求驱动的计划 |
| `--discover-only` | 在发现与建图之后停止，跳过生成和执行 |

## 快速开始：从 IDE 智能体

对你的智能体说："用用户 qa@example.com 测试 http://localhost:3000 这个应用"。
它会串联 `blackbox_*` MCP 工具。它们都接受
相同的结构化参数（`config_path`、`url`、`username`、`password`、
`max_routes`），且状态会持久化在输出目录下，因此各阶段可以
跨多次调用组合。

| 工具 | 用途 |
|------|---------|
| `blackbox_discover_app` | 打开应用、检测并执行登录、爬取路由、捕获产物证据，保存 `discovery.json`、`interaction_graph.json` 和 `blackbox_report.json` |
| `blackbox_detect_login` | 只检测登录表单的定位器，无需凭据 |
| `blackbox_perform_login` | 检测表单并真正登录，报告落地路由 |
| `blackbox_crawl_routes` | 登录加安全 BFS 爬取，返回路由图 |
| `blackbox_analyze_page` | 对单个页面分类并列出其可交互元素（`page_url` 参数） |
| `blackbox_build_interaction_graph` | 基于已保存的发现结果构建可序列化的交互图 |
| `blackbox_generate_playwright_tests` | 基于已保存的发现结果确定性地生成 Playwright 测试（接受 `prd_file`） |
| `blackbox_run_playwright_tests` | 执行生成的测试，带逐用例结果以及录像和截图证据 |
| `blackbox_collect_evidence` | 索引全部产物证据：截图、录像、trace、报告 JSON |
| `blackbox_publish_results` | 把测试集和最新执行发布到 Divine Web TCM（接受 `project_id` 和 `recreate_project`） |
| `blackbox_summarize_findings` | 用一份 JSON 汇总路由图、bug 候选项和测试结果，供智能体推理 |

除了数据流之外没有固定顺序：图、生成或执行之前必须先有
发现结果。`blackbox_discover_app` 是编排好的
入口点，它产出后续各阶段所读取的一切。

## 选择器策略

定位器按以下优先级选择：

1. `data-testid` / `data-cy` / `data-test`
2. ARIA role 加可访问名称
3. `<label>` 文本
4. 占位符
5. input 的 `name` / `type` / `autocomplete`
6. 按钮或链接文本
7. 稳定的 CSS 路径
8. XPath（仅作最后手段）

设置 `crawl.ignoreTestIds: true` 可禁用第一选择器优先级，这适合
验证一套测试集在没有 testid 约定的应用上依然可用。

## 配置

同一个引擎也可以从配置文件运行。当存在 `ui.mode: "blackbox"` 段时，
前端生命周期执行会自动使用黑盒引擎：

```jsonc
{
  "mode": "frontend",
  "baseUrl": "http://localhost:3000",
  "ui": {
    "mode": "blackbox",
    "targetUrl": "http://localhost:3000",
    "auth": { "strategy": "form", "loginUrl": "/login",
              "username": "qa@example.com", "password": "password123" },
    "crawl": { "maxDepth": 3, "maxRoutes": 30, "maxActionsPerPage": 20,
               "include": [], "exclude": ["/logout", "/billing", "/payment"],
               "safeMode": true, "ignoreTestIds": false },
    "selectors": { "loginUsername": "", "loginPassword": "", "loginSubmit": "" },
    "testGeneration": { "includeSmoke": true, "includeAuth": true,
                        "includeNavigation": true, "includeForms": true,
                        "includeTables": true, "allowMutation": false }
  }
}
```

`selectors.*` 是可选的手工覆盖项，优先于检测结果。除非
`testGeneration.allowMutation: true`，否则做校验探测时表单会以
空内容提交。完整 schema 见
[配置参考](/docs/reference/configuration/)。

## PRD 驱动的计划

带来一份 markdown PRD，计划就会在确定性基线之上变成需求驱动：

```bash
divine zero blackbox --url http://localhost:3000 \
    --username qa@example.com --password password123 --prd PRD.md
```

或者在配置中设置顶层 `"prdFile": "PRD.md"`，或向
`blackbox_generate_playwright_tests` 传 `prd_file`。PRD 会被解析为功能与
需求，工作区 LLM 针对已发现的路由和定位器规划语义用例，
每个生成的 Playwright 主体都会做静态校验。校验失败的主体
会降级为安全的按路由渲染探测，因此 PRD 用例永远不会消失。
这条路径需要 LLM：参见
[自带 LLM](/docs/guides/llm-setup/)。

## 产物证据布局

```text
divine-output/
├── frontend/
│   ├── TCxxx_*.py                  # generated tests (evidence wrapper included)
│   ├── TCxxx.result.json           # per-test steps + video + screenshot
│   └── tmp/
│       ├── blackbox/*.png          # per-route crawl screenshots
│       ├── discovery.json
│       ├── interaction_graph.json
│       ├── blackbox_cases.json
│       ├── blackbox_results.json
│       └── videos/
└── reports/blackbox_report.json    # route map, bug candidates, summary
```

生成的文件复用标准产物证据包装（按步骤截图、
录像、`.result.json`），并通过常规执行器运行。更多关于产物证据的内容：
[产物证据](/docs/concepts/evidence/)。

## 发布到 Web TCM

`blackbox_publish_results` 把测试集和最新执行（包括
录像和截图证据）推送到 Divine Web TCM。不需要 `project_id`：
服务器会按目标主机的 slug 找到或创建一个项目。

:::note
只要设置了 `DIVINE_API_URL` 和 `DIVINE_API_KEY`，
`blackbox_run_playwright_tests` 就会自动发布，而发布
失败会让执行阶段失败。结果永远不会悄悄留在本地。
:::

## 保证与限制

- 独立 CLI 无需 Divine 服务器即可运行；MCP 工具要求 Divine API key 和已通过验证的工作区 LLM。
- 安全模式默认开启；破坏性链接会被记录在
  `skippedRoutes` 中，永远不会被访问。
- 从应用中移除所有 testid 都不得破坏登录或生成；
  testid 只是第一选择器优先级。
- 只能通过 JavaScript `navigate()` 调用访问、没有
  `<a href>` 的 SPA 路由，目前尚未被发现有。
