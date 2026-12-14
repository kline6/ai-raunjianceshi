---
title: 常见问题
description: 关于 Divine 的许可、LLM 要求、支持的 IDE、数据隐私、CI，以及与其他工具对比的常见问题。
---

## Divine 免费吗？

免费。Divine 以 Apache-2.0 许可开源，并被设计为可自托管。当前产品没有托管计费，也没有按席位定价。如产生模型服务商费用，仍由你与服务商之间处理。

## 试用 Divine 最快的方式是什么？

`npx @kline/divine onboard` 会在你的笔记本上启动完整平台，并接好你 IDE 的 MCP 配置。无需 Docker。随后在 Settings 中配置并验证工作区 LLM，再启动 MCP 或执行。参见[本地一体化](/docs/install/local-bundle/)。

## 我需要 LLM API key 吗？

不一定需要 API key。在连接 LLM 之前，手工测试用例管理即可使用。MCP、执行和 AI 工作流要求一个已通过验证的工作区服务商，它可以使用 API key、自托管 base URL，或受支持的登录流程。参见 [LLM 就绪状态](/docs/reference/llm-readiness/)。

## MCP 能直接使用我的 Claude 或 Cursor 模型吗？

不能。Divine 读取为该工作区保存的、已通过验证的 LLM 配置，并通过其 API 代理补全请求。MCP 客户端只会拿到 Divine API URL 和 key；服务商凭据加密保存在服务器上。

## 支持哪些 IDE？

任何支持 MCP 的客户端。安装器为 Claude Code、Claude Desktop、Cursor、Windsurf、Codex、Gemini CLI、VS Code（Copilot）、Copilot CLI、opencode 和 Antigravity 提供一等目标，另有 `generic-json` 目标可为任何其他客户端打印可移植的配置片段。参见[安装 MCP 服务器](/docs/install/mcp-server/)。

## Divine 能测试没有源代码的应用吗？

能。黑盒 DOM 引擎只需一个 URL 和测试凭据即可测试任意 Web 应用：它检测登录表单、安全爬取路由、生成 Playwright 测试并记录产物证据。无需代码仓库访问权限；但工作区 LLM 必须已通过验证。参见[黑盒测试](/docs/guides/blackbox-testing/)。

## 哪些数据会离开我的机器？

平台数据留在你自托管的 Postgres 和对象存储中。LLM 请求只发往该工作区配置的服务商；选择 Ollama 或 vLLM 即可让推理留在你自己的基础设施上。MCP 服务器只会向 `DIVINE_API_URL` 指定的 Divine API 发布数据。

## Divine 与 TestRail 有何不同？

TestRail 只做手工测试管理：没有执行器，且闭源。Divine 提供可比的 TCM 能力（测试用例、测试集、执行、可追溯性、分析），外加确定性的执行引擎与产物证据，可自托管且开源。

## Divine 与 Playwright 有何不同？

Playwright 是测试执行器，而且非常出色；Divine 在其之上构建，而不是与之竞争。Divine 在执行器周围补上工作流层：决定测什么、管理测试用例、通过 MCP 服务商（浏览器、HTTP、数据库）执行步骤、收集产物证据并出具报告。

## Divine 与闭源托管测试平台有何不同？

闭源托管测试平台把执行与模型都放在厂商侧。Divine 采用 Apache-2.0、可自托管，并允许每个工作区接入自己受支持的 LLM 服务商。

## Divine 可用于生产环境吗？

Divine 处于 v1.0 之前并在积极开发中。核心闭环已端到端跑通（TCM、执行器、产物证据、MCP 服务器、黑盒引擎、CI 门禁），但 1.0 之前仍会有破坏性变更。升级时请锁定版本并阅读版本说明。

## 产物证据存放在哪里？

执行过程会通过 API 把截图、视频、HAR 和日志上传到对象存储（默认 MinIO，生产环境可用任意 S3 兼容存储）。参见[产物证据](/docs/concepts/evidence/)。

## Divine 能在 CI 中工作吗？

能。`npx -y @kline/divine-mcp ci` 会跑完整生命周期、发布 PR 评论，并以 `0`（通过）、`1`（测试失败）或 `2`（基础设施错误）退出，因此可用作合并门禁。平台还会发出 CI webhook，并与 GitHub、GitLab、Jira 和 Slack 集成。参见[使用 GitHub Actions 做 CI](/docs/guides/ci-github-action/)。

## Divine 能测什么？

开箱即可测 Web UI（通过 `playwright` MCP 服务商）、REST API（`api-http`）和 Postgres（`postgres`）。由于每个步骤都通过 MCP 服务商派发，你可以注册更多服务商以触达其他目标。服务商管理端点参见 [API 参考](/docs/reference/api/)。

## 可以在离线隔离环境中运行 Divine 吗？

可以。使用自托管模型（如 Ollama 或 vLLM）以及 Helm 的离线隔离（air-gapped）values 即可。Divine API 必须能够访问该模型端点。参见[自托管](/docs/guides/self-hosting/)。

## 测试失败时会发生什么？

失败的步骤会自动登记一个缺陷，并把它与产物证据关联起来。对编码智能体而言，`get_failure_context` MCP 工具会返回一个紧凑的 markdown 包（错误、失败步骤、DOM 片段、控制台、网络、产物证据链接），其体量适配智能体上下文窗口。参见[失败上下文](/docs/guides/failure-context/)。

## 我如何参与贡献？

阅读 `CLAUDE.md`（具有约束力的仓库约定）和 `docs/ROADMAP.md`（构建状态的唯一事实来源），挑选下一个未勾选的验收标准，并按每个验收标准开一个 PR。推送前 `make ci` 必须通过。仓库还包含 `CONTRIBUTING.md`、`CODE_OF_CONDUCT.md` 和 `SECURITY.md`。
