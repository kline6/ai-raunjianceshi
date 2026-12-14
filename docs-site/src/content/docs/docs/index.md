---
title: Divine 文档
description: 可自托管的开源 QA 平台。手工测试管理、由 MCP 驱动的确定性执行器，以及按工作区配置的 LLM。
---

Divine 是一个可自托管、开源的 QA 平台（Apache-2.0，v1.0 之前）。手工测试管理开箱即用；在使用 MCP、执行和 AI 工作流之前，先为工作区连接 LLM：

- **手工测试用例管理。** 项目、测试集、含步骤的测试用例、执行、基于规则的缺陷、可追溯性、分析、CI webhook。
- **通过 MCP 的确定性执行器。** 每个测试步骤都通过一个 MCP 服务商（`playwright`、`api-http`、`postgres`）派发，并附带实时日志、截图和按测试录像的产物证据。
- **自带 LLM。** 在 Web UI 中为每个工作区配置任意服务商（Anthropic、OpenAI、Gemini、自托管的 Ollama 或 vLLM，或任意 OpenAI 兼容 URL）。服务商的部署位置不改变功能集合。
- **面向 IDE 智能体的 MCP 服务器。** `npx -y @kline/divine-mcp` 为 Claude Code、Cursor 或 Codex 提供完整的测试生命周期：分析、生成、执行、报告、发布。
- **黑盒 DOM 引擎。** 只需一个 URL 和测试凭据即可测试任意 Web 应用：登录检测、安全爬取、确定性的 Playwright 生成、产物证据。无需代码仓库访问权限。
- **三种测试方式齐备。** 基于 URL 的黑盒、基于代码仓库的灰盒，以及通过运行你已有的 pytest/Vitest/Jest 测试集实现的白盒——同一套 TCM、同一份可追溯性矩阵，每个测试用例都标注它实际观测到的内容。参见[黑盒、灰盒、白盒](/docs/concepts/testing-approaches/)。

## 适用人群

- **使用 AI 编码智能体的开发者**，希望智能体自行验证其工作：生成测试、执行测试、读取失败、修复代码、重跑直到通过。
- **QA 工程师**，需要托管的测试用例、确定性执行和产物证据，同时不愿被厂商锁定或按席位付费的 SaaS 定价。
- **没有专职 QA 的小团队**，希望在不必按席位购买平台的情况下获得真正的测试体系。

## 选择你的路径

### 我想把一切放在自己的笔记本上（一条命令）

推荐的独立开发者快速上手方式：Web 仪表盘、基于 SQLite 的 API、执行监督进程，以及你 IDE 的 MCP 配置——无需 Docker。

```bash
npx @kline/divine onboard
```

- [本地一体化安装](/docs/install/local-bundle/)
- [快速开始](/docs/guides/getting-started/)

### 我想从 IDE 中测试（仅 MCP 服务器）

最轻量的路径：用一条命令把你的编码智能体连接到 Divine 服务器。

```bash
npx -y @kline/divine-mcp init
```

- [安装 MCP 服务器](/docs/install/mcp-server/)
- [智能体工作流](/docs/guides/agent-workflow/)
- [基于 URL 的黑盒测试](/docs/guides/blackbox-testing/)
- [白盒：运行你自己的 pytest/Vitest/Jest 测试集](/docs/guides/whitebox-testing/)
- [MCP 工具参考](/docs/reference/mcp-tools/)

### 我想在服务器上部署完整平台

自行运行 Web TCM、API、执行器与存储，基于 Postgres 和对象存储。

```bash
make docker-up
```

- [快速开始](/docs/guides/getting-started/)
- [Docker Compose 安装](/docs/install/docker/)
- [Kubernetes（Helm）](/docs/install/kubernetes/)
- [自托管指南](/docs/guides/self-hosting/)
- [第一个测试教程](/docs/guides/tutorial/)

### 我想接入 CI

用测试结果门禁合并，并从你的流水线中发布 PR 评论。

```bash
npx -y @kline/divine-mcp ci --config divine.config.json
```

- [GitHub Action 指南](/docs/guides/ci-github-action/)
- [CLI 参考](/docs/reference/cli/)

## 了解核心概念

- [工作原理](/docs/concepts/how-it-works/)：分析、生成、执行、报告的生命周期。
- [数据模型](/docs/concepts/data-model/)：工作区、项目、测试集、测试用例、执行、缺陷。
- [产物证据](/docs/concepts/evidence/)：截图、视频、日志，以及它们的存放位置。
- [LLM 就绪状态](/docs/reference/llm-readiness/)：MCP 与执行何时可用。

## 参考

- [MCP 工具](/docs/reference/mcp-tools/)：IDE 智能体可用的全部 22 个工具。
- [CLI](/docs/reference/cli/)：npx 启动器、生命周期 CLI 和平台 CLI。
- [配置](/docs/reference/configuration/)：`divine.config.json` 的每一个字段。
- [REST API](/docs/reference/api/)：端点概览与鉴权。
- [环境变量](/docs/reference/environment/)：API、执行器、CLI 和 MCP 的设置。

## 帮助

- [故障排查](/docs/help/troubleshooting/)
- [常见问题](/docs/help/faq/)

:::note
Divine 仍处于 v1.0 之前并在积极开发中。在工作区显式配置并验证服务商之前，不会发起任何 LLM 调用。在此之前手工 TCM 仍然可用；MCP 和执行保持停止状态。参见 [LLM 配置](/docs/guides/llm-setup/)。
:::
