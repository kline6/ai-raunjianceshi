---
title: "教程：你的第一次执行"
description: 针对一个 Next.js 应用的完整首次执行，从 init 到一次失败的测试、修复、重跑变绿以及发布。
---

本教程把完整闭环走一遍，端到端：针对一个 Next.js 应用搭好 MCP 服务器，
让智能体生成并执行测试，遇到一次真实的失败，用 `get_failure_context`
修复它，重跑变绿，然后把结果发布到一个 Divine 工作区。

本教程中的命令输出仅作示意。你的路径、数量和用例
名称会不同，但形态不会变。

:::tip
还想要 Web 仪表盘？`npx @kline/divine onboard` 会在本地启动完整
平台并用一条命令接好你的 IDE——参见
[本地一体化](/docs/install/local-bundle/)。本教程使用一个已有的
Divine 服务器。
:::

## 前置条件

- 一个能在本地运行的 Next.js 应用（任何 Web 应用都行；Next.js、Vite、
  Express 和 Django 会被自动检测）
- `PATH` 中有 Node 18+ 和 Python 3.11+
- 一个支持 MCP 的 IDE 智能体：Claude Code、Cursor 或 Windsurf
- 一个 Divine API URL 和 API key
- 一个已在 **Settings，然后 LLM** 中保存并验证的工作区 LLM

## 步骤 1：init

在应用仓库的根目录下：

```bash
npx -y @kline/divine-mcp init
```

输出示例：

```bash
DIVINE_API_URL [http://localhost:4000]: http://localhost:4000
DIVINE_API_KEY (sk_divine_…): ********

Done: claude-code, server mode, nextjs app.
  wrote /home/you/acme-shop/.mcp.json
  wrote /home/you/acme-shop/divine.config.json
Restart your IDE, then tell the agent: "test my app".
```

写入了两个文件。`divine.config.json` 用检测到的框架默认值
为生命周期提供初始配置：

```json
{
  "mode": "frontend",
  "projectName": "acme-shop",
  "projectPath": ".",
  "baseUrl": "http://localhost:3000",
  "server": {
    "autostart": false,
    "startCommand": ""
  }
}
```

该 IDE 的 MCP 配置中还多了一条 `divine` 条目，包含
`DIVINE_API_URL` 和 `DIVINE_API_KEY`。服务商凭据仍加密保存在
Divine 服务器上，不会被复制进 IDE 配置。

重启你的 IDE 以加载新的 MCP 服务器，然后启动你的应用：

```bash
npm run dev   # serving http://localhost:3000
```

## 步骤 2：生成测试用例

在智能体对话中：

> 测试我的应用：http://localhost:3000

智能体首先调用 `analyze_project`，它对仓库做静态分析。
每个 Divine 工具都返回相同的信封。结果示例：

```json
{
  "success": true,
  "summary": "analyzed frontend: 6 pages",
  "data": { "pages": ["/", "/login", "/products", "/cart", "..."] },
  "artifacts": [],
  "errors": []
}
```

接着它调用 `generate_test_cases`，把分析结果变成一份 PRD、一份
测试计划和可运行的测试文件。结果示例：

```json
{
  "success": true,
  "summary": "generated 8 test case(s) for frontend",
  "data": { "cases": ["..."] },
  "artifacts": [
    "divine-output/frontend/standard_prd.json",
    "divine-output/frontend/divine_frontend_test_plan.json",
    "divine-output/frontend/tmp/code_summary.json",
    "divine-output/frontend/TC001_login_with_valid_credentials.py",
    "divine-output/frontend/TC002_login_rejects_wrong_password.py",
    "divine-output/frontend/TC003_add_product_to_cart.py"
  ],
  "errors": []
}
```

这些测试文件就是普通的、驱动 Playwright 的 Python 脚本，被写到
`divine-output/frontend/` 下。随便打开一个；你可以像阅读和编辑任何自己写的
测试一样阅读和编辑它。

## 步骤 3：执行，并遇到一次失败

智能体调用 `run_tests`，它针对你正在运行的应用执行生成的用例
并记录产物证据（按步骤截图，浏览器执行还有录像）。结果示例：

```json
{
  "success": false,
  "summary": "7 passed, 1 failed (8 total)",
  "data": { "results": ["..."] },
  "artifacts": ["divine-output/reports/summary.md"],
  "errors": ["TC003_add_product_to_cart failed"]
}
```

有一个用例失败了。这正是最有意思的部分。

## 步骤 4：获取失败上下文

智能体调用 `get_failure_context`。它不重跑任何东西：它读取
上次执行已存储的结果，返回一个智能体可读的修复
信息包。结果示例：

```json
{
  "success": true,
  "summary": "1 failing case(s); context ready for repair",
  "data": {
    "failed_cases": 1,
    "failure_context": "## TC003_add_product_to_cart\n\n- step: click 'Add to cart'\n- error: locator 'button[data-testid=add-to-cart]' not found\n- page: /products/42\n..."
  },
  "artifacts": [],
  "errors": []
}
```

有了这段上下文留在对话中，智能体就能准确看到是哪个步骤
失败了、在哪个页面上、涉及哪个选择器或哪条断言。可能有两种结果：

- **测试写错了**（过时的选择器、错误的假设）：智能体修改
  `divine-output/frontend/` 下生成的测试文件。
- **应用写错了**（一个真实的 bug）：智能体指出你仓库中
  出问题的那段代码并提出修复方案。

本例中应用重命名了按钮的 test id，因此智能体更新了
`TC003_add_product_to_cart.py` 中的选择器。如何引导这一步，参见
[失败上下文](/docs/guides/failure-context/)。

## 步骤 5：重跑变绿

让智能体再跑一次，或者直接说"重跑测试"。它会再次调用
`run_tests`。结果示例：

```json
{
  "success": true,
  "summary": "8 passed, 0 failed (8 total)",
  "data": { "results": ["..."] },
  "artifacts": ["divine-output/reports/summary.md"],
  "errors": []
}
```

`generate_report` 会基于已存储的摘要重新输出报告包，而不会
重跑：

```json
{
  "success": true,
  "summary": "report available at divine-output/reports",
  "artifacts": [
    "divine-output/reports/summary.md",
    "divine-output/reports/summary.json",
    "divine-output/reports/summary.html",
    "divine-output/frontend/tmp/raw_report.md"
  ],
  "errors": []
}
```

在浏览器中打开 `divine-output/reports/summary.html`，即可看到带产物证据链接的
完整按用例、按步骤视图。

## 步骤 6：查看已发布的执行

MCP 服务器会把测试用例、结果和产物证据发布到由其 API key 选定的
工作区。打开 Web 仪表盘查看该次执行、检查它的产物证据，
并与你的团队共享。

`sync_tcm` 可随时报告本地事实来源镜像。结果
示例：

```json
{
  "success": true,
  "summary": "TCM mirror: 8 case(s), 2 run(s)",
  "data": { "cases": 8, "runs": 2 },
  "artifacts": [
    "divine-output/tcm/cases.json",
    "divine-output/tcm/runs.json"
  ],
  "errors": []
}
```

打开 Web UI：这八个用例会出现在 **Test Cases** 下，执行
详情页会按步骤回放产物证据。

## 你刚刚做了什么

1. `init` 把 MCP 服务器接入了你的 IDE，并生成了配置骨架
2. 智能体分析了仓库并生成了可运行的用例
3. 一次执行失败了；`get_failure_context` 把确切的失败步骤交给了智能体
4. 一次修复之后，测试集跑绿了
5. 服务器模式把所有这些发布到了团队 TCM

## 下一步

- [智能体工作流](/docs/guides/agent-workflow/)：日常使用的提示词模式
- [黑盒测试](/docs/guides/blackbox-testing/)：测试你没有
  仓库的应用
- [MCP 工具参考](/docs/reference/mcp-tools/)：全部工具与参数
- [配置参考](/docs/reference/configuration/)：调优
  `divine.config.json`，包括应用自启动
- [使用 GitHub Actions 做 CI](/docs/guides/ci-github-action/)：用同一条
  生命周期门禁合并
