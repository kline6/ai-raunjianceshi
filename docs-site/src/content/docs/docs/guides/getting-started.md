---
title: 快速开始
description: 把 Divine 接入你的 IDE，并在大约十分钟内跑完第一个生成的测试。
---

这是一条 10 分钟的路径：选一条安装路线，运行一条配置命令，
重启你的 IDE，然后让智能体测试你的应用。

## 选择你的路线

| 路线 | 你能得到什么 | 需要什么 |
|-------|--------------|-------|
| **本地一体化** | 笔记本上的完整平台——仪表盘 + SQLite + MCP 接线，一条命令，无需 Docker | Node 18+、uv |
| **MCP 客户端配置** | 你的 IDE 智能体连接到一个已有的 Divine 工作区 | Node 18+、Python 3.11+、API URL + key |
| **完整平台（服务器）** | 上述一切运行在 Postgres + 对象存储上，全团队共享 | Docker |

单人使用又想要仪表盘？`npx @kline/divine onboard` 会在本地启动它
并创建 API 凭据——参见[本地一体化](/docs/install/local-bundle/)。

## 路线 1：在 IDE 中使用 MCP 服务器

### 1. 运行 init

在你想测试的项目根目录下：

```bash
npx -y @kline/divine-mcp init
```

`init` 会检测你的 IDE（从项目标记判断 Claude Code 或 Cursor；Windsurf 请传
`--ide windsurf`）以及你的框架——前端（Next.js、Nuxt、
SvelteKit、Astro、Remix、Qwik、Gatsby、CRA、Vite、Vue、Angular）和后端，
覆盖 Node（Express、NestJS、Fastify、Koa、Hapi、AdonisJS）、Python（Django、
FastAPI、Flask）、Ruby（Rails）、PHP（Laravel）、Go（Gin、Echo、Fiber）以及 Rust
（Actix Web、Axum、Rocket）。它会询问 Divine API URL 和 key。

它会写入两个文件：

- `divine.config.json`：该项目的测试配置（mode、base URL）
- 你 IDE 的 MCP 配置，其中会合并一条 `divine` 条目，与你已有的
  MCP 服务器并列

完整的参数参考和各 IDE 细节：
[安装 MCP 服务器](/docs/install/mcp-server/)。

重启 IDE 之前，先在 Divine 中打开 **Settings，然后 LLM** 并验证
工作区服务商。工作区未就绪时，MCP 启动会中止。

### 2. 重启你的 IDE

MCP 配置在启动时读取。重启 Claude Code、Cursor 或 Windsurf，让
`divine` 服务器出现在智能体的工具列表中。

### 3. 启动你的应用

智能体测试的是正在运行的应用。照常启动它，例如：

```bash
npm run dev   # your app on http://localhost:3000
```

### 4. 给智能体第一条提示

在你 IDE 的智能体对话中：

> 测试我的应用：http://localhost:3000

智能体会用上 Divine 的工具并走完整个生命周期：

1. `analyze_project`：静态分析代码仓库（页面或端点）
2. `generate_test_cases`：编写测试计划与可运行的测试文件
3. `run_tests`：带着产物证据对你运行中的应用执行这些测试
4. `generate_report`：输出一份人类可读的摘要

### 你会得到什么

所有内容都会落到你项目下的 `divine-output/`：

- **测试用例**：一份测试计划，加上形如 `TC001_*.py` 的可运行测试文件
- **一次执行**：按测试用例的通过与失败，记录在 `tcm/cases.json` 和
  `tcm/runs.json` 中
- **产物证据**：前端执行时的按步骤截图和录像，在执行过程中
  捕获
- **一份报告**：`reports/summary.md`、`summary.json` 和 `summary.html`

如果有东西失败，让智能体调用 `get_failure_context`：它会返回一个
智能体可读的信息包，涵盖上次执行中失败的测试用例，供智能体
提出修复方案。参见[失败上下文](/docs/guides/failure-context/)。

:::tip
无法访问你想测试的应用的代码仓库？黑盒引擎仅凭一个 URL
和测试凭据即可测试任意 Web 应用。参见
[黑盒测试](/docs/guides/blackbox-testing/)。
:::

## 路线 2：完整平台

当你需要面向团队的 Web TCM 时，运行完整平台：共享的测试用例、
执行历史、产物证据回放、缺陷和分析。

### 1. 启动它

```bash
git clone https://github.com/kline6/ai-raunjianceshi && cd ai-raunjianceshi
cp .env.example .env    # set secrets + super-admin, see the install guide
make docker-up
```

打开 <http://localhost:3000>，用 `.env` 中的超级管理员凭据登录。
完整步骤说明（包括每一个值得修改的 `.env` 值）：
[使用 Docker Compose 安装](/docs/install/docker/)。

### 2. 把你的 IDE 接上去

配置并验证一个 LLM，在 Web UI 中创建一个 API key，然后运行 init：

```bash
npx -y @kline/divine-mcp init \
  --api-url http://localhost:4000 --api-key sk_divine_xxx
```

智能体工作流会把测试用例、执行和产物证据发布到 Web TCM 中。

### 3. 同样的第一条提示

重启 IDE 并再次提问：

> 测试我的应用：http://localhost:3000

执行结束后打开 Web UI：生成的测试用例会出现在
**Test Cases** 下，执行详情页会展示每个步骤的结果，并附
截图和录像。

## 接下来去哪

- [教程：你的第一次执行](/docs/guides/tutorial/)：一个完整的实操示例，
  其中包含一个失败的测试、`get_failure_context`、修复以及发布
- [工作原理](/docs/concepts/how-it-works/)：生命周期背后的
  架构
- [智能体工作流](/docs/guides/agent-workflow/)：驱动智能体的提示词与
  模式
- [MCP 工具参考](/docs/reference/mcp-tools/)：每个工具、逐个参数的
  说明
- [配置参考](/docs/reference/configuration/)：`divine.config.json`
  支持的所有内容
- [常见问题](/docs/help/faq/)和[故障排查](/docs/help/troubleshooting/)
