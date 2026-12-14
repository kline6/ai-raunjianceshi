---
title: 自带 LLM
description: 连接并验证 Divine MCP、执行和 AI 工作流所使用的按工作区 LLM。
---

Divine 使用为每个工作区配置的 LLM。该服务商可以是托管 API、自托管模型，
或某个受支持的登录式服务商；只要连接测试成功，所有选项都会解锁同一套
Divine 功能。

在配置 LLM 之前，手工测试用例管理仍然可用。
MCP 启动、测试执行和 AI 工作流要求工作区的 LLM 状态为
`ready`。

## 配置服务商

1. 打开 **Settings，然后 LLM**。
2. 选择一个服务商和模型。
3. 输入所需的 API key、base URL，或完成该服务商的登录。
4. 保存配置。
5. 选择 **Test connection**。

保存或更换服务商会清除其验证状态。连接测试成功后，系统会记录
`last_validated_at`，并为该工作区启用 MCP 和执行，无需重启进程。

## 服务商要求

| 服务商 | 要求 |
|---|---|
| `ollama`、`llamacpp`、`vllm`、`lmstudio` | 可达的 `base_url`；无需服务商 API key |
| `anthropic`、`openai`、`gemini`、`groq`、`openrouter`、`azure`、`deepseek` | 服务商 API key |
| `bedrock`、`vertex` | IAM 或环境中已有的凭据 |
| `chatgpt` | 使用 ChatGPT 账号登录 |
| `google-vertex` | Google 登录，以及已启用 Vertex AI 的 GCP 项目 |
| `google-codeassist` | Google 登录；使用 Code Assist 配额 |
| `antigravity` | 使用 Antigravity 登录 |
| `custom` | OpenAI 兼容的 `base_url`；是否需要 key 取决于网关 |
| `mock` | 用于开发与 CI 的确定性响应 |

配置按工作区生效，且无需重启进程即可生效。服务商密钥以 AES-GCM
加密存储，保存后仅以脱敏提示的形式显示。

## MCP 如何使用 LLM

MCP 配置中只包含 Divine API URL 和一个 API key。服务器在启动时校验
该 key 以及工作区的 LLM 状态。LLM 相关计算会发送到
Divine 的 `/api/v1/llm/complete` 代理；MCP 进程始终不会接收到
服务商密钥，也不会把推理工作委托给 MCP 客户端。

Divine 将配置的模型用于测试规划、代码生成、运行时
翻译和失败诊断。生成的代码在执行前仍会经过结构与
编译检查。

## 保持推理私有

在 Divine API 可访问的基础设施上运行 Ollama、llama.cpp、vLLM 或 LM Studio，
并在工作区中配置其 base URL。这样模型
流量会保留在你的网络内部，同时保持相同的产品行为。

完整的状态契约参见 [LLM 就绪状态](/docs/reference/llm-readiness/)，部署细节参见[自托管](/docs/guides/self-hosting/)。
