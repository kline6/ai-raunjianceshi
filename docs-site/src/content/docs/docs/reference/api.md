---
title: REST API 参考
description: Divine REST API 概览——/api/v1 下的端点、API key 鉴权，以及按分组浏览的主要端点。
---

Divine API 是一个 FastAPI 应用。所有 REST 端点都在 `/api/v1` 前缀下
（两个例外：能力探测与 WebSocket 网关，二者都在根路径）。运行中的实例会提供自己始终最新的契约：

- 交互式文档（Swagger UI）：`/docs`
- OpenAPI 3 schema：`GET /openapi.json`

官方的 [Python SDK](https://github.com/kline6/ai-raunjianceshi/tree/main/sdk/python) 与 [TypeScript SDK](https://github.com/kline6/ai-raunjianceshi/tree/main/sdk/typescript) 都跟随这份 schema。

## 鉴权

- **Bearer token。** 发送 `Authorization: Bearer <token>`。交互式用户通过登录流程获得会话；
  程序化客户端使用 API key。
- **API key。** 按工作区创建：`POST /api/v1/workspaces/{workspaceId}/api-keys`。用
  `GET /api/v1/api-keys/whoami` 校验 key 并查看它绑定到什么（MCP 服务器
  启动时调用的也是这个接口）。
- **工作区作用域。** 用 `X-Workspace-Id` 头为请求划定作用域（CLI 的 `--workspace`
  参数设置的正是它）。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/api-keys/whoami` | 识别调用方 API key（工作区/项目绑定） |
| GET | `/api/v1/workspaces/{workspaceId}/api-keys` | 列出工作区的 API key |
| POST | `/api/v1/workspaces/{workspaceId}/api-keys` | 创建 API key |
| DELETE | `/api/v1/workspaces/{workspaceId}/api-keys/{keyId}` | 吊销 API key |

## 项目与测试集

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/projects` | 列出项目（分页） |
| GET | `/api/v1/projects/{project_id}` | 项目详情 |
| POST | `/api/v1/projects` | 创建项目 |
| PATCH | `/api/v1/projects/{project_id}` | 更新项目 |
| DELETE | `/api/v1/projects/{project_id}` | 软删除项目 |
| POST | `/api/v1/projects/{project_id}/restore` | 恢复已删除项目 |
| GET | `/api/v1/suites` | 列出测试集 |
| GET | `/api/v1/suites/{suite_id}` | 测试集详情 |
| POST | `/api/v1/suites` | 创建测试集 |
| PATCH | `/api/v1/suites/{suite_id}` | 更新测试集 |
| DELETE | `/api/v1/suites/{suite_id}` | 软删除测试集 |
| POST | `/api/v1/suites/{suite_id}/restore` | 恢复已删除测试集 |

## 测试用例

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/test-cases` | 列出测试用例（分页、可筛选） |
| GET | `/api/v1/test-cases/search` | 搜索测试用例（配置了 embedding 时语义搜索，否则词法搜索） |
| GET | `/api/v1/test-cases/{case_id}` | 测试用例详情 |
| GET | `/api/v1/test-cases/{case_id}/steps` | 列出测试用例的步骤 |
| POST | `/api/v1/test-cases` | 创建测试用例 |
| PATCH | `/api/v1/test-cases/{case_id}` | 更新测试用例 |
| PATCH | `/api/v1/test-cases/{case_id}/steps` | 替换测试用例的步骤 |
| POST | `/api/v1/test-cases/{case_id}/steps` | 添加一个步骤 |
| PATCH | `/api/v1/test-cases/{case_id}/steps/reorder` | 重排步骤 |
| POST | `/api/v1/test-cases/{case_id}/run` | 为单个测试用例排队一次执行 |
| POST | `/api/v1/test-cases/{case_id}/duplicate` | 复制测试用例 |
| DELETE | `/api/v1/test-cases/{case_id}` | 软删除测试用例 |
| POST | `/api/v1/test-cases/bulk-update` | 批量更新测试用例 |
| POST | `/api/v1/test-cases/{case_id}/restore` | 恢复已删除的测试用例 |
| GET | `/api/v1/test-cases/{case_id}/export` | 导出测试用例 |

## 执行、产物与产物证据

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/runs` | 列出执行（分页） |
| GET | `/api/v1/runs/summary` | 聚合执行汇总 |
| GET | `/api/v1/runs/{run_id}` | 执行详情 |
| GET | `/api/v1/runs/{run_id}/steps` | 按步骤的结果 |
| GET | `/api/v1/runs/{run_id}/report.junit` | JUnit XML 报告 |
| GET | `/api/v1/runs/{run_id}/replay` | 逐步回放负载 |
| GET | `/api/v1/runs/{run_id}/logs` | 分页执行日志 |
| GET | `/api/v1/runs/{run_id}/artifacts` | 列出产物（截图、视频、HAR、日志） |
| GET | `/api/v1/runs/{run_id}/artifacts/{artifact_id}` | 单个产物的预签名下载 URL |
| GET | `/api/v1/runs/{run_id}/artifacts/{artifact_id}/raw` | 通过 API 流式输出产物字节 |
| GET | `/api/v1/runs/{run_id}/network` | 捕获的网络活动 |
| POST | `/api/v1/runs` | 为一组选中的测试用例排队执行（202 Accepted） |
| POST | `/api/v1/suites/{suite_id}/run` | 为整个测试集排队执行（202 Accepted） |
| POST | `/api/v1/runs/{run_id}/cancel` | 取消一次执行 |
| POST | `/api/v1/runs/{run_id}/rerun` | 重新排队一次已结束的执行（202 Accepted） |

产物存储在哪里、如何从执行器流向对象存储，参见[产物证据](/docs/concepts/evidence/)。

## 缺陷

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/defects` | 列出缺陷（分页） |
| GET | `/api/v1/defects/{defect_id}` | 缺陷详情 |
| GET | `/api/v1/defects/{defect_id}/timeline` | 缺陷时间线 |
| POST | `/api/v1/defects` | 创建缺陷 |
| PATCH | `/api/v1/defects/{defect_id}` | 更新缺陷 |
| POST | `/api/v1/defects/{defect_id}/sync-external` | 与外部跟踪系统（Jira/GitHub）同步 |

## 需求与可追溯性

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/requirements` | 列出需求（分页） |
| GET | `/api/v1/requirements/{requirement_id}` | 需求详情 |
| POST | `/api/v1/requirements` | 创建需求 |
| PATCH | `/api/v1/requirements/{requirement_id}` | 更新需求 |
| DELETE | `/api/v1/requirements/{requirement_id}` | 软删除需求 |
| POST | `/api/v1/requirements/{requirement_id}/restore` | 恢复需求 |
| POST | `/api/v1/requirements/{requirement_id}/links` | 关联一个测试用例 |
| DELETE | `/api/v1/requirements/{requirement_id}/links/{case_id}` | 解除测试用例关联 |
| GET | `/api/v1/traceability/matrix` | 需求/测试用例/缺陷的可追溯性矩阵 |

## 生成器

生成器的可用性通过 `/capabilities` 暴露；由 MCP 驱动的生成需要已校验的
工作区 LLM。

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/v1/generators/classify` | 对输入分类以选择生成器 |
| POST | `/api/v1/generators/openapi` | 从 OpenAPI 规范生成测试用例 |
| POST | `/api/v1/generators/prd` | 从 PRD 生成测试用例（LLM） |
| POST | `/api/v1/generators/url-semantic` | 从 URL 语义生成测试用例（LLM） |
| POST | `/api/v1/generators/mcp-discovery` | 从 MCP 服务商发现结果生成测试用例 |
| POST | `/api/v1/generators/crawler` | 从一次爬取生成测试用例 |
| POST | `/api/v1/generators/recorder/sessions` | 启动浏览器录制会话 |
| POST | `/api/v1/generators/recorder/sessions/{session_id}/finalize` | 把录制固化为测试用例 |
| DELETE | `/api/v1/generators/recorder/sessions/{session_id}` | 丢弃录制会话 |
| POST | `/api/v1/generators/diff-select` | 选出受某次 diff 影响的测试用例 |

## 摄取（供 MCP 服务器与 CI 使用）

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/v1/ingest/resolve-project` | 发布前校验/修复项目绑定 |
| POST | `/api/v1/test-cases/bulk-import` | 把生成的测试用例批量导入测试集 |
| POST | `/api/v1/runs/ingest` | 摄取一次外部执行的执行结果与产物证据 |

## 能力、LLM 配置与 MCP 服务商

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/capabilities` | LLM 就绪状态与功能开关（根路径，无 `/api/v1` 前缀） |
| GET | `/capabilities/health` | 能力健康探测 |
| GET | `/api/v1/workspaces/{workspaceId}/llm-config` | 读取工作区 LLM 配置 |
| PUT | `/api/v1/workspaces/{workspaceId}/llm-config` | 设置工作区 LLM 服务商 |
| POST | `/api/v1/workspaces/{workspaceId}/llm-config/test` | 测试已配置的服务商 |
| DELETE | `/api/v1/workspaces/{workspaceId}/llm-config` | 移除 LLM 配置；MCP 与执行将不可用 |
| GET | `/api/v1/workspaces/{workspaceId}/llm-config/models` | 列出该服务商可用的模型 |
| GET | `/api/v1/mcp/providers` | 列出 MCP 服务商 |
| GET | `/api/v1/mcp/providers/{provider_id}` | 服务商详情 |
| POST | `/api/v1/mcp/providers` | 注册服务商 |
| POST | `/api/v1/mcp/providers/test-connection` | 保存前探测服务商配置 |
| PATCH | `/api/v1/mcp/providers/{provider_id}` | 更新服务商 |
| DELETE | `/api/v1/mcp/providers/{provider_id}` | 移除服务商 |
| POST | `/api/v1/mcp/providers/{provider_id}/discover` | 发现该服务商的工具 |
| POST | `/api/v1/mcp/providers/{provider_id}/invoke` | 调用服务商的一个工具 |
| GET | `/api/v1/mcp/routing` | 读取 target-kind 路由表 |
| PUT | `/api/v1/mcp/routing` | 更新路由表 |

LLM 服务商在这里（或 Web UI 的 Settings、LLM）配置，永远不通过环境变量配置。参见
[LLM 配置](/docs/guides/llm-setup/)。

## 集成与入站 webhook

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/integrations` | 列出集成 |
| GET | `/api/v1/integrations/{integration_id}` | 集成详情 |
| POST | `/api/v1/integrations` | 创建集成 |
| PATCH | `/api/v1/integrations/{integration_id}` | 更新集成 |
| DELETE | `/api/v1/integrations/{integration_id}` | 移除集成 |
| POST | `/api/v1/integrations/{integration_id}/test` | 测试一个集成 |
| POST | `/api/v1/integrations/{integration_id}/sync` | 触发一次同步 |
| POST | `/api/v1/integrations/jira/test-connection` | 校验 Jira 凭据 |
| POST | `/api/v1/integrations/github/test-connection` | 校验 GitHub 凭据 |
| POST | `/api/v1/webhooks/github` | 入站 GitHub webhook |
| POST | `/api/v1/webhooks/gitlab` | 入站 GitLab webhook |
| POST | `/api/v1/webhooks/jira` | 入站 Jira webhook |

## 分析

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/analytics/kpis` | 核心 KPI |
| GET | `/api/v1/analytics/pass-rate` | 通过率时间序列 |
| GET | `/api/v1/analytics/coverage` | 覆盖率拆分 |
| GET | `/api/v1/analytics/flaky` | 不稳定用例排名 |
| GET | `/api/v1/analytics/heatmap` | 活动热力图 |
| GET | `/api/v1/analytics/readiness` | 发布就绪度 |

## 工作区

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/workspaces` | 列出调用方所属工作区 |
| POST | `/api/v1/workspaces` | 创建工作区 |
| GET | `/api/v1/workspaces/{workspace_id}` | 工作区详情 |
| PATCH | `/api/v1/workspaces/{workspace_id}` | 更新工作区 |
| DELETE | `/api/v1/workspaces/{workspace_id}` | 删除工作区 |
| GET | `/api/v1/workspaces/{workspace_id}/members` | 列出成员 |
| POST | `/api/v1/workspaces/{workspace_id}/members` | 添加成员 |
| PATCH | `/api/v1/workspaces/{workspace_id}/members/{user_id}` | 修改成员角色 |
| DELETE | `/api/v1/workspaces/{workspace_id}/members/{user_id}` | 移除成员 |
| POST | `/api/v1/workspaces/{workspace_id}/export` | 启动工作区导出 |
| GET | `/api/v1/workspaces/{workspace_id}/export/{job_id}` | 轮询导出任务 |
| POST | `/api/v1/workspaces/import` | 导入工作区归档 |

## WebSocket（实时执行日志）

| 方法 | 路径 | 用途 |
|---|---|---|
| WS | `/ws?token=<jwt>` | 经 JWT 鉴权的 WebSocket，用于实时执行状态与日志 |

该网关挂载在根路径（不在 `/api/v1` 下）。连接后，客户端发送
`subscribe` / `unsubscribe` / `ping` 消息以关注其工作区内
的执行。Web UI 的实时执行视图使用的就是这个通道。

## 其它接口面

API 还挂载了鉴权与用户管理、邀请、文件、文档、eval 执行、审计日志、
收件箱通知、自主度、成本跟踪、智能体对话、LLM 代理
（`/llm/complete`，供 MCP 代码生成使用）、提示词以及智能体插件等路由。
可在运行中的实例上通过 `/docs` 浏览它们。
