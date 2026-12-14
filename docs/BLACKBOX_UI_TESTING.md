# 黑盒 DOM UI 测试（Zero + MCP）

> 状态：已构建（2026-07-02）。引擎：`packages/lifecycle/src/divine_lifecycle/blackbox/`。

**不需要仓库**即可测试任何 Web 应用 —— 一个 URL、测试凭据和一个范围就够了。
确定性执行（ZERO 层级，无需 LLM/API Key）。一套共享引擎，三个使用方：

| 使用方 | 方式 |
|---|---|
| **Zero** | `divine zero blackbox --url … --username … --password …`，或在配置驱动的生命周期中使用 `analysisSource: "blackbox"` |
| **MCP**  | 面向 Claude Code / Cursor / Codex 的 `blackbox_*` 工具（见下文） |
| **LLM**  | `discovery.json` / `interaction_graph.json` 是模型可直接使用的上下文 |

## 它做什么

1. 打开真实 Chromium，加载目标 URL。
2. **启发式识别登录表单** —— 邮箱/用户名输入、密码
   输入、记住我、提交按钮 —— 依据 label、placeholder、`name`、
   `type`、`autocomplete`、ARIA 与按钮文本。`data-testid` 只是
   *最高优先级*的选择器层级，**绝不是必需条件**。
3. 登录，校验跳转，失败时记录错误区域。
4. **爬取**导航栏/侧边栏/菜单路由（BFS），带上限（`maxDepth`、
   `maxRoutes`）与 **safeMode**（默认开启）：绝不跟随/点击
   删除/移除/登出/计费/支付/发布/批准风格的控件。
5. 每个页面：截图、控制台错误、网络失败（5xx + 失败
   请求）、空白/崩溃检测，以及**页面类型分类**：
   `login | dashboard | list | detail | form | modal | empty | error |
   forbidden | not_found | blank`。
6. 构建可序列化的**交互图**（page/form/table/modal/action
   节点；navigation/submit/validation 边）。
7. 从发现到的定位器**生成确定性 Playwright 测试**：
   应用加载、无关键控制台错误、登录有效/无效、登录后的落地页、
   对发现路由的导航冒烟、列表/表格渲染、
   搜索过滤、分页、安全的空提交表单校验、模态
   关闭。生成的文件复用标准证据包装（逐步
   截图、视频、`.result.json`），并走常规执行器运行 ——
   发布到 Divine 服务器无需改动即可工作。
8. 写出 `blackbox_report.json`：路由图、证据索引、缺陷候选。

## 选择器策略（优先级顺序）

1. `data-testid` / `data-cy` / `data-test`
2. ARIA role + 无障碍名称
3. `<label>` 文本
4. placeholder
5. input `name` / `type` / `autocomplete`
6. 按钮/链接文本
7. 稳定的 CSS 路径
8. XPath（仅最后手段）

`crawl.ignoreTestIds: true` 禁用第 1 层 —— 用于验证一套测试
在没有 testid 约定的应用上仍能持续工作。

## 安全的表单填充

仅在需要填充时使用；除非 `testGeneration.allowMutation: true`，
表单在校验探测时以**空**提交：

| 字段 | 取值 |
|---|---|
| email | `qa+<token>@example.com` |
| password | 来自配置的凭据 |
| text | `Test value` |
| number | `1` |
| date | 今天（ISO） |
| select | 第一个非空选项 |
| textarea | `Automated QA test value` |

## 配置（`divine.config.json`）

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

`selectors.*` 是可选手工覆盖项（原生 CSS 或完整的
`page.…` 表达式），优先级高于自动检测。存在 `ui.mode: "blackbox"`
段时，前端生命周期执行会自动使用黑盒引擎
（`analysisSource` 隐含生效）。示例：`divine-example/frontend/divine.blackbox.config.json`。

## CLI（Zero）

```bash
divine zero blackbox --url http://localhost:3000 \
    --username qa@example.com --password password123
divine zero ui --config divine.config.json        # alias
divine zero blackbox --config divine.config.json --max-routes 30
divine zero blackbox --url … --headed --record-video
divine zero blackbox --url … --discover-only        # stop after discovery/graph
divine test --config divine.config.json            # full lifecycle (blackbox via ui section)
divine mcp                                          # stdio MCP server
```

## MCP 工具

全部接受 `{config_path?, url?, username?, password?, max_routes?}`；状态会
持久化到输出目录，因此各阶段可以跨调用组合：

| 工具 | 用途 |
|---|---|
| `blackbox_discover_app` | 登录 + 爬取 + 证据；写出 `discovery.json`、`interaction_graph.json`、`blackbox_report.json` |
| `blackbox_detect_login` | 仅登录表单定位器（无需凭据） |
| `blackbox_perform_login` | 检测并真正登录；返回落地路由 |
| `blackbox_crawl_routes` | 聚焦路由图 |
| `blackbox_analyze_page` | 对单条路由分类（`page_url` 参数） |
| `blackbox_build_interaction_graph` | 从已保存的发现结果构图 |
| `blackbox_generate_playwright_tests` | 确定性测试文件 |
| `blackbox_run_playwright_tests` | 执行；结果 + 证据 |
| `blackbox_collect_evidence` | 索引截图/视频/trace/报告 |
| `blackbox_summarize_findings` | 路由图 + 缺陷候选 + 结果 |
| `blackbox_publish_results` | 把测试集 + 最近一次执行（视频/截图证据）推送进 Divine Web TCM —— 无需 `project_id`：服务器会按目标主机 slug 查找或创建项目。只要设置了 `DIVINE_API_URL`/`DIVINE_API_KEY`，**`blackbox_run_playwright_tests` 就会自动调用它**；发布失败会使该执行阶段失败（结果绝不悄悄留在本地） |
| `bootstrap_project` | 浏览器配置向导 → 写出 `divine.config.json`（+ PRD.md） |

## 证据目录结构

```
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
│       └── videos/…
└── reports/blackbox_report.json    # route map, bug candidates, summary
```

## PRD 上传流程

带上一份 **markdown** PRD（必须是该格式），测试计划就会在确定性基线之上
变为需求驱动：

```bash
divine zero blackbox --url http://localhost:3000 \
    --username qa@example.com --password password123 --prd PRD.md
```

或用配置：顶层 `"prdFile": "PRD.md"`。MCP 侧：
`blackbox_generate_playwright_tests` 接受 `prd_file`。

流程：`prd_ingest` 解析 markdown（标题 → 特性、列表项 →
需求；产物 `prd_ingest.json`）→ 工作区 LLM（经服务器的
`/llm/complete` 代理，同一 `DIVINE_API_KEY`）针对**已发现**的路由/定位器规划语义用例
→ 每个用例的 Playwright 主体由 LLM 编写并做静态校验（禁止 import、禁止 `re`、禁止
`to_have_url`/`wait_for_url`，必须能编译）—— 校验失败的主体
降级为安全的「路由渲染」探测，使该 PRD 用例永不消失。
空/全新安装的情况也已处理：规划器被告知优先选择空状态 /
校验 / 认证流程以及自建数据流程；除非
`testGeneration.allowMutation`，变更操作保持关闭。

质量边界（如实说明）：确定性基线稳定；PRD 用例的
通过率取决于工作区所用模型。稳定的强模型可干净通过；
跨上游做负载均衡的网关型服务，在约 13 个 PRD 用例中会产生 0–5 个
字面猜测型断言失败 —— 以 FAILED 加证据可见，绝不静默。

## 保证 / 限制

* Zero 模式**无需 LLM、无需 API Key**；只要生命周期 MCP 服务器能运行的地方，MCP 工具就能运行。
* 旧的 divine-example testid 约定*只是*选择器第 1 层；
  从应用中移除所有 testid 不得破坏登录或生成
  （由 `tests/test_blackbox.py` + `ignoreTestIds` 开关覆盖）。
* SafeMode 默认开启；破坏性链接被记录到
  `skippedRoutes`，绝不访问。
* 只能通过 JS `navigate()` 到达的 SPA 路由（没有 `<a href>`）目前
  尚未被发现 —— 与爬取分析器相同的限制。
