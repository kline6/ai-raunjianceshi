# LLM 就绪状态与功能门禁

> 当前约定。此前的 ZERO / LOCAL / CLOUD 能力层级已移除。
> 服务商所处位置不是产品层级：Ollama 与托管模型 API 遵循
> 相同的就绪状态生命周期。

## 工作区状态

| `llm.status` | 含义 | 创建执行与调用 MCP 工具 | AI 功能 |
|---|---|---|---|
| `not_configured` | 没有生效的工作区 LLM 配置 | 阻断 | 阻断 |
| `validation_required` | 已保存或已变更，但尚未通过连接测试 | 阻断 | 阻断 |
| `ready` | 生效配置已有 `last_validated_at` | 在原有权限与运行条件下可用 | 可用 |

手动测试用例管理、查看已有执行、身份认证、工作区管理和 LLM
设置不依赖模型就绪。创建、批量执行、重跑及门禁启动须使用已验证
的模型配置；即使套件只包含确定性步骤，也不能绕过就绪门禁。
MCP 服务商的配置不等同于实际调用工具；实际调用需要 `ready`。
智能体测试生成、运行时步骤翻译、AI 缺陷诊断和提示词实验也需要 `ready`。

## 事实来源

生效的 `llm_configs` 行是事实来源。服务商凭据以 AES-GCM 加密
存储，永不返回给浏览器或 MCP 客户端。
保存或变更服务商会清除 `last_validated_at`；连接测试成功
则写入它。启动过程使用该持久化结果，不会为了探测就绪状态
而消耗一次补全。

`GET /capabilities` 暴露 `llm.status` 与功能开关，而不是层级。API 门禁
返回 `409 LLM_NOT_READY`，并附带当前状态和设置页链接。

## MCP 约定

客户端配置只包含 `DIVINE_API_URL` 和 `DIVINE_API_KEY`。启动时
通过 `/api/v1/api-keys/whoami` 验证凭据。LLM 工作通过
`/api/v1/llm/complete` 代理；MCP sampling 与本地回退链都不存在。
## 产品发布形态

当前发布版本是免费的自托管产品。“Divine Cloud”保留给未来由
Divine 托管的协作服务，状态为 **即将推出**。它不是 LLM 服务商分类、
能力状态或定价开关。企业版发布形态被有意排除在范围之外。
