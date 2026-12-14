---
title: LLM 就绪状态
description: 工作区的 LLM 验证如何在不分产品版本的前提下控制 MCP、执行与 AI 功能。
---

Divine 只有一个产品。服务商的部署位置与鉴权方式不会
产生不同的版本：托管 API、自托管模型和受支持的登录式
服务商，在验证通过后解锁相同的功能面。

## 工作区状态

| `llm.status` | 含义 | 执行与 MCP | AI 功能 |
|---|---|---|---|
| `not_configured` | 没有生效中的工作区 LLM 配置 | 确定性执行与工具可用 | 阻断 |
| `validation_required` | 已保存或已变更，但尚未做连接测试 | 确定性执行与工具可用 | 阻断 |
| `ready` | 生效配置存在成功的 `last_validated_at` 结果 | 全部执行与工具可用 | 启用 |

手工测试用例管理、确定性测试执行（Playwright、API HTTP、
Postgres 等）、MCP 操作、鉴权、工作区管理和 LLM
设置在任意状态下都可用。AI 专属工作流（智能体测试
生成、运行时步骤翻译、AI 缺陷诊断和提示词实验）
要求处于 `ready`。
## 验证生命周期

打开 **Settings，然后 LLM**，选择服务商、输入其连接信息、
保存配置，然后运行 **Test connection**。保存或更换
服务商会清除先前的验证结果。连接测试成功后会记录
`last_validated_at`，并立即为该工作区启用 MCP 和执行。

服务商凭据使用 AES-GCM 加密，且永远不会返回给
浏览器或 MCP 客户端。启动时读取已持久化的验证结果，
不会仅仅为了检查就绪状态而消耗一次 LLM 补全。

`GET /capabilities` 暴露 `llm.status` 与各功能开关。当工作区未就绪时，
受保护的 API 操作会返回 `409 LLM_NOT_READY`。

## MCP 契约

MCP 客户端只会收到 `DIVINE_API_URL` 和 `DIVINE_API_KEY`。启动时
它通过 `/api/v1/api-keys/whoami` 验证凭据。补全请求
走 `/api/v1/llm/complete`，因此服务商凭据始终留在服务器上。
不支持由 MCP 客户端自行提供推理，也不支持 MCP 离线模式。

## 产品打包

当前版本是免费、可自托管的 Divine 产品。**Divine Cloud**
保留给未来的 Divine 托管协作服务，状态为即将推出
（Coming Soon）。它不是 LLM 服务商分类、功能开关或定价层级。

服务商配置参见[自带 LLM](/docs/guides/llm-setup/)，客户端配置参见
[安装 MCP 服务器](/docs/install/mcp-server/)。
