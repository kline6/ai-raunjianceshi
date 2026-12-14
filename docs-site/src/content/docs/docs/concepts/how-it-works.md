---
title: Divine 的工作原理
description: 从引导到报告的 Divine 流水线、MCP 与 CLI 两个入口，以及 API、仪表盘、执行器和 MCP 服务器如何协同工作。
---

Divine 是一个 MCP 原生的测试平台。你把它指向一个应用，它会分析这个应用是什么、生成测试用例、通过 MCP 服务商确定性地执行这些用例、记录产物证据，并把一切发布到受管理的仪表盘。你 IDE 中的 AI 智能体可以驱动整个闭环，你也可以在终端里这样做。

本页解释这条流水线及其背后的架构。实体模型参见[数据模型](/docs/concepts/data-model/)，记录了哪些内容参见[产物证据](/docs/concepts/evidence/)。

## 流水线

无论由 IDE 智能体还是 CLI 驱动，每次会话都会走过相同的阶段：

```text
bootstrap -> analyze / crawl -> plan -> generate cases -> run -> evidence -> publish -> report
```

1. **引导（Bootstrap）。** Divine 准备环境：一个浏览器配置向导会安装黑盒引擎所需的内容，你的入口点提供目标（一个仓库路径，或一个 URL 加测试凭据）以及诸如路由数量上限和爬取深度上限之类的选项。

2. **分析或爬取。** Divine 先弄清楚这个应用是什么，再决定测什么。两种模式汇入相同的下游阶段：
   - **基于仓库：** Divine 读取项目源码，检测前后端的分界，并检查 API 面（包括 OpenAPI 定义）。
   - **黑盒：** 无需仓库。给 Divine 一个 URL 和测试凭据；它会检测登录表单、完成登录、安全地爬取路由、分析每个页面的 DOM，并构建交互图。安全模式默认开启，因此除非你显式关闭，破坏性链接和操作都会被跳过。参见[黑盒测试](/docs/guides/blackbox-testing/)。

3. **计划（Plan）。** 分析结果变成测试计划。计划过程基于规则且是确定性的；当你的工作区配置了 LLM 时，也可以改由 Markdown 格式的 PRD 来驱动计划。

4. **生成测试用例。** 计划变成结构化的测试用例（标题、slug、步骤、预期结果）以及可执行的 Playwright 规格。Divine 使用已通过验证的工作区 LLM 来完成计划与代码生成。参见 [LLM 就绪状态](/docs/reference/llm-readiness/)。

5. **执行（Run）。** 执行永远是确定性的。在平台上，执行器会通过 MCP 服务商派发每个测试步骤：`playwright` 用于真实浏览器步骤，`api-http` 用于 HTTP 调用，`postgres` 用于数据库校验。实时状态通过 WebSocket 流式推送到执行详情页，执行可以被取消或重跑。执行器是唯一决定通过或失败的组件，LLM 永远不做这个决定。

6. **产物证据。** 截图、按测试录像、DOM 快照、控制台日志和网络抓包都会上传到对象存储，并挂到产生它们的确切执行步骤上。参见[产物证据](/docs/concepts/evidence/)。

7. **发布（Publish）。** 测试用例、执行和产物证据会使用提供给 MCP 进程的 API key 持久化到你的 Divine 实例。

8. **报告（Report）。** 执行结果会被浓缩为人类或智能体真正会读的内容：来自 CLI 和 MCP 工具的结构化报告，以及 Web 应用中的仪表盘、通过率分析和可追溯性矩阵。失败可以自动登记基于规则的缺陷。

## 两个入口

两个入口都是同一个生命周期包之上的薄封装，因此产出的结果完全一致。

### 通过 MCP 服务器的 IDE 智能体

Divine MCP 服务器是一个 stdio JSON-RPC 服务器，它把完整生命周期暴露为工具：仓库分析（`analyze_project`、`generate_test_cases`、`run_tests`、`generate_report`、`sync_tcm`）、黑盒引擎（`blackbox_discover_app` 及其同族工具）以及 PRD 摄取。把它加入你 IDE 的 MCP 配置，剩下的交给智能体：

```bash
# npm launcher
npx -y @kline/divine-mcp

# or via uv
uvx --from kline-divine-lifecycle divine-mcp
```

一次典型的智能体会话是这样的：

```text
"Please test the checkout flow"           (you, in your IDE)
  -> agent: analyze_project / blackbox_discover_app
  -> agent: generate_test_cases
  -> agent: run_tests
  -> FAIL on step 3
  -> agent: reads the failure output and evidence
  -> agent: edits application code
  -> agent: run_tests                     -> PASS
  -> agent: sync_tcm                      (publish to the platform)
```

参见[安装 MCP 服务器](/docs/install/mcp-server/)、[MCP 工具参考](/docs/reference/mcp-tools/)和[智能体工作流指南](/docs/guides/agent-workflow/)。

### CLI

在终端或 CI 任务中运行同一条流水线：

```bash
# Blackbox: test a running app by URL, no repo needed
divine zero blackbox --url https://staging.example.com \
  --username qa@example.com --password '...'

# Run from a config file
divine test --config divine.config.json

# Start the MCP server on stdio
divine mcp
```

设置 `DIVINE_API_URL` 和 `DIVINE_API_KEY` 以连接你的实例。MCP 启动时还会校验工作区 LLM 是否就绪。参见 [CLI 参考](/docs/reference/cli/)和[使用 GitHub Actions 做 CI](/docs/guides/ci-github-action/)。

## 架构

```text
        IDE agent                        You / CI
   (Claude Code, Cursor, ...)           (terminal)
            |                               |
            v                               v
     +--------------+               +--------------+
     |  MCP server  |               |     CLI      |
     |   (stdio)    |               |  (divine)   |
     +------+-------+               +------+-------+
            |     same lifecycle package   |
            +--------------+---------------+
                           |  publish (REST, API key)
                           v
+-----------+   REST + WebSocket   +---------------+
|    Web    | <------------------> |     API       |
| dashboard |                      |   (FastAPI)   |
+-----------+                      +-------+-------+
                                            |
            +----------------+--------------+---------------+
            v                v                              v
      +----------+     +----------+   run jobs      +---------------+
      | Postgres |     |  Redis   | --------------> |    Runner     |
      +----------+     +----------+                 | (ARQ workers) |
            ^                                       +-------+-------+
            |          +------------+   artifacts           |
            +----------| MinIO / S3 | <---------------------+
                       +------------+                       |
                                          per step MCP calls|
                                                            v
                                    +------------------------------------+
                                    |           MCP providers            |
                                    |  playwright   api-http   postgres  |
                                    +------------------------------------+
```

各组成部分：

| 组件 | 它是什么 | 它做什么 |
|-----------|-----------|--------------|
| **API** | FastAPI 服务 | REST 端点、WebSocket 日志流、鉴权、按工作区的能力解析、集成 |
| **Web 仪表盘** | React SPA（Vite） | 测试用例管理、带录像的实时执行详情、仪表盘、分析、缺陷、可追溯性、设置 |
| **执行器** | ARQ worker 进程 | 从 Redis 取出执行任务、把每个步骤派发给 MCP 服务商、流式输出日志、上传产物 |
| **MCP 服务器** | stdio JSON-RPC 进程 | 把生命周期（分析、生成、执行、发布）作为 MCP 工具暴露给 IDE 智能体 |
| **Postgres** | 数据库 | 全部实体：工作区、测试用例、执行、缺陷等等 |
| **Redis** | 队列与发布/订阅 | 供执行器使用的执行任务队列、实时日志分发 |
| **MinIO / S3** | 对象存储 | 执行产物：截图、视频、日志、抓包 |

安装指南参见 [Docker](/docs/install/docker/)、[Kubernetes](/docs/install/kubernetes/) 和[从源码安装](/docs/install/from-source/)。

## 双向的 MCP

Divine 的架构特征在于它站在 Model Context Protocol 的两侧：

- **作为 MCP 服务器**，它为 IDE 智能体提供覆盖整个测试生命周期的强类型工具。
- **作为 MCP 客户端宿主**，它的执行器通过 MCP 服务商执行每个测试步骤。浏览器点击、HTTP 请求和数据库查询都通过强类型的工具调用流转。

每个测试步骤声明一个 `target_kind`（例如 `FE_WEB`、`BE_REST`、`DATA`），并可选地声明一个具体的 `mcp_provider`。当服务商留空时，一张路由表会把目标类型映射到默认服务商：`FE_WEB` 路由到 Playwright 服务商，`BE_REST` 到 HTTP 服务商，`DATA` 到 Postgres 服务商。单个测试用例可以混用多个服务商，例如先在 Postgres 中插入一行，然后调用 API，最后在真实浏览器中校验结果。

内置服务商随镜像分发，并在每个工作区中预先注册：`playwright`、`api-http` 和 `postgres` 是主要的三家，此外还有 `graphql`、`mysql`、`mongo`、`kubernetes` 和 `grpc` 可用。你也可以从仪表盘注册自己的 MCP 服务器。

## LLM 就绪状态

在连接模型之前，手工测试用例管理仍然可用。
MCP 生命周期与执行只有在工作区拥有已通过验证的 LLM 之后才会启动。
执行始终保持确定性：由 MCP 服务商和断言决定通过或
失败，而 LLM 负责计划、代码生成、运行时翻译
和诊断。参见 [LLM 就绪状态](/docs/reference/llm-readiness/)。

:::tip
端到端体验这条流水线最快的方式是[快速开始指南](/docs/guides/getting-started/)：连接一个服务商，然后针对一个 URL 跑一次黑盒测试，无需任何代码仓库。
:::

## 下一步

- [快速开始](/docs/guides/getting-started/)：几分钟内完成第一次执行
- [数据模型](/docs/concepts/data-model/)：这些实体分别是什么
- [产物证据](/docs/concepts/evidence/)：记录了哪些内容、存放在哪里
- [失败上下文](/docs/guides/failure-context/)：智能体如何消费失败信息
