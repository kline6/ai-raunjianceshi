---
title: 从 IDE 智能体发起测试
description: 在 Claude Code 或 Cursor 中驱动完整的 Divine 闭环。生成测试、执行、读取失败、修复代码并发布结果。
---

Divine 把整个测试生命周期暴露为 MCP 工具。你的 IDE 智能体
（Claude Code、Cursor 或任意 MCP 客户端）在对话中调用它们：分析
项目、生成测试用例、在真实浏览器中执行，并且在执行
失败时拉取一份紧凑的失败信息包、修复应用代码、再重新执行。
测试变成了你开口索取的东西，而不是你写脚本去编排的东西。

## 前置条件

- Divine MCP 服务器已接入你的 IDE。参见
  [安装 MCP 服务器](/docs/install/mcp-server/)。
- 在服务器的 `env` 块中设置 `DIVINE_API_URL` 和 `DIVINE_API_KEY`。
  服务器会在启动时通过 `GET /api/v1/api-keys/whoami` 校验它们，
  任一缺失或被拒绝都会拒绝启动。该 key 固定了每个工具发布时所进入的
  工作区和项目。
- 运行智能体的机器上装有 Node 18+ 和 Python 3.11+。

一个最小的 `.mcp.json`：

```json
{
  "mcpServers": {
    "divine": {
      "command": "npx",
      "args": ["-y", "@kline/divine-mcp"],
      "env": {
        "DIVINE_API_URL": "http://localhost:4000",
        "DIVINE_API_KEY": "sk_divine_..."
      }
    }
  }
}
```

## 闭环一览

```text
bootstrap_project / analyze_project     understand the app, write the config
        |
generate_test_cases                     PRD + plan + runnable test files
  (or generate_backend_tests /
       generate_frontend_tests)
        |
run_tests                               start app, wait ready, execute, report
        |
   all green? ──yes──> generate_report / sync_tcm / publish to the web TCM
        |
        no
        |
get_failure_context                     compact failure bundle (max 8 KB)
        |
agent edits the APPLICATION code
        |
run_tests again ──> green
```

## 基于仓库的工具

这 11 个工具接受 `config_path`（默认 `divine.config.json`）。另外 11 个
工具是用于纯 URL 测试的 `blackbox_*` 家族，参见
[黑盒测试](/docs/guides/blackbox-testing/)。全部 22 个工具及其 schema 的完整清单
见 [MCP 工具参考](/docs/reference/mcp-tools/)。

| 工具 | 它做什么 |
|------|--------------|
| `bootstrap_project` | 打开一个浏览器配置向导（目标 URL、凭据、爬取范围、可选的 markdown PRD 上传）并写入 `divine.config.json`。没有配置时先调用它。 |
| `analyze_project` | 对目标项目做静态分析。列出端点（后端）或页面（前端）。 |
| `generate_test_cases` | 执行分析，构建 PRD 与测试计划，并导出可运行的测试文件。 |
| `generate_backend_tests` | 生成后端（requests）测试文件。若配置 mode 不是 `backend` 则报错。 |
| `generate_frontend_tests` | 生成前端（Playwright）测试文件。若配置 mode 不是 `frontend` 则报错。 |
| `run_tests` | 按配置声明的 mode 运行完整生命周期：启动、等待就绪、执行、报告。 |
| `run_backend_tests` / `run_frontend_tests` | 同样的生命周期，但被 mode 守卫限定在一侧。 |
| `get_failure_context` | 返回上一次执行受预算约束的失败信息包。参见[失败上下文](/docs/guides/failure-context/)。 |
| `generate_report` | 不重新执行，直接重新呈现上一次执行的报告产物。 |
| `sync_tcm` | 报告 TCM 镜像情况（测试用例与执行数量，以及文件路径）。 |

每个工具都返回同样的信封结构，因此智能体总能拿到
可机器解析的输出：

```json
{
  "success": true,
  "summary": "generated 12 test case(s) for frontend",
  "data": {},
  "artifacts": ["divine-output/frontend/TC001_login_works.py"],
  "errors": []
}
```

预期内的失败（配置有误、目标未就绪）从不抛出异常。它们会以
`success: false` 返回并填好 `errors`，这样智能体可以作出反应，而不是
崩掉。

## 示例提示词及其触发行为

**"为这个项目配置 Divine。"**
智能体调用 `bootstrap_project`，`project_path` 指向该仓库。
会打开一个浏览器向导，让你填写目标 URL、测试凭据
和爬取范围。该工具返回已写入的 `divine.config.json` 的路径。
你也可以手工编写配置：参见
[配置参考](/docs/reference/configuration/)。

**"这个应用里哪些东西可测？"**
智能体调用 `analyze_project`。对后端配置，它返回
检测到的端点；对前端配置，返回页面以及它们是否
受保护。

**"为这个应用生成测试。"**
智能体调用 `generate_test_cases`。返回的信封中会列出生成的测试用例
以及导出的测试文件（作为产物）。如果你的配置 mode 是固定的，
智能体可能改用 `generate_frontend_tests` 或 `generate_backend_tests`；
那些工具在 mode 不匹配时会尽早报错，而不是生成错误的东西。

**"执行测试。"**
智能体调用 `run_tests`。Divine 启动应用、等待就绪、
在真实浏览器中（前端）或针对 API（后端）执行每个用例、
记录产物证据，并在设置了 API 凭据时把测试用例、执行和录像发布到 Web
TCM。

**"给我看上一次的报告。"**
智能体调用 `generate_report`，它会返回上一次执行的 `summary.md`、
`summary.json` 和 `summary.html` 的路径，而不会重跑任何东西。
`sync_tcm` 则用测试用例与执行数量回答"镜像了什么、在哪里"。

## 在失败处闭合闭环

正是这一部分让智能体工作流不止于一个测试执行器。一个
贴近真实的会话：

```text
You:    Run the tests.
Agent:  run_tests(config_path="divine.config.json")
        -> success=false, "9 case(s): 7 passed, 2 failed"

Agent:  get_failure_context(config_path="divine.config.json")
        -> "2 failing case(s); context ready for repair"
        -> data.failure_context (markdown, <= 8 KB):
           Test user_can_submit_checkout failed at step 3/6.
           Error: TimeoutError: locator("#submit-btn") not found.
           DOM excerpt shows the button now renders as
           <button id="checkout-submit">.

Agent:  edits src/pages/Checkout.tsx so the submit button keeps its
        stable id, then:
        run_tests(config_path="divine.config.json")
        -> success=true, "9 case(s): 9 passed"
```

失败信息包包含失败的步骤、错误、失败选择器附近的 DOM 片段、
控制台错误与警告、非 2xx 的网络调用，以及指向截图和录像证据的
链接。它被刻意做得足够小，以便
放进智能体的上下文窗口，让智能体无需手工打开录像就能诊断。细节与确切格式见
[失败上下文](/docs/guides/failure-context/)。

:::tip
工具描述本身就会告诉智能体：只要某次执行报告了失败的测试
且它打算修改代码，就应调用 `get_failure_context`。你
很少需要显式要求它；"修复失败的测试"就够了。
:::

## 重跑与项目绑定

执行会发布到由配置中 `publish.projectId` 标识的 Divine 项目。如果该项目
在服务器上已被删除，重跑会失败，而不是
悄悄新建一个项目。执行类工具（`run_tests`、
`run_backend_tests`、`run_frontend_tests`）对这种情况接受一个显式的
`recreate_project: true` 参数；重建永远不会隐式发生。

## 结果落在哪里

设置了 `DIVINE_API_URL` 和 `DIVINE_API_KEY` 后，每次执行都会把测试用例、
执行、按步骤日志和录像证据发布到 Web TCM，由 QA 工程师
评审并拥有该测试集。同一个闭环也可以借助
[GitHub Action](/docs/guides/ci-github-action/) 在 CI 中无人值守运行，使用相同的配置和
退出码。

## 下一步

- 测试一个你没有仓库的应用：[黑盒测试](/docs/guides/blackbox-testing/)
- 在你自己的模型上加入 AI 辅助计划：[自带 LLM](/docs/guides/llm-setup/)
- 用测试结果门禁合并：[使用 GitHub Action 做 CI](/docs/guides/ci-github-action/)
