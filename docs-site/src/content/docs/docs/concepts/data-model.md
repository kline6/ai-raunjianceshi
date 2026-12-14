---
title: 数据模型
description: 工作区、项目、测试集、测试用例、执行、缺陷、需求与产物，它们之间如何关联，以及各自在仪表盘中的位置。
---

Divine 产出的一切都存在于一个规模不大、可预期的层级结构中。本页逐一介绍这些实体、它们的关联方式，以及它们在 Web 仪表盘中各自出现的位置。

## 层级结构

```text
Workspace
 |-- Members (roles: OWNER, ADMIN, QA, VIEWER)
 |-- Projects
 |    |-- Suites
 |    |    +-- Test cases
 |    |         +-- Steps (action, expected, code, mcp_provider, target_kind)
 |    |-- Runs
 |    |    +-- Run steps
 |    |         +-- Artifacts (screenshot, video, HAR, DOM snapshot, ...)
 |    +-- Requirements <-> Test cases (traceability links)
 |-- Defects (link to a test case, run, and requirement)
 |    +-- External issues (Jira, Linear, GitHub)
 |-- MCP providers (registry)
 |-- LLM config (drives workspace LLM readiness)
 |-- Integrations
 +-- Audit log
```

一切都按工作区隔离。API 请求通过你的工作区成员身份解析，其他工作区的对象会被直接视为不存在。

## 工作区与成员

**工作区**是租户边界：你的团队、你的数据、你的配置。它拥有：

- **成员**及其角色：`OWNER`、`ADMIN`、`QA` 或 `VIEWER`。入驻采用邀请制。
- **LLM 配置**，在 Settings 中设置，它决定该工作区的 [LLM 就绪状态](/docs/reference/llm-readiness/)。
- **MCP 路由覆盖**：按工作区维护的 `target_kind` 到首选 MCP 服务商的映射。

## 项目与测试集

**项目**围绕一个应用聚合测试工作。项目拥有测试集、执行和需求。项目可以指定一个**门禁测试集**：由 webhook 触发的 CI 执行所针对的那个测试集。

**测试集**是测试用例的逻辑分组（冒烟、回归、结账流程）。测试集带有手工排序，可以定义自己的 MCP 路由覆盖（测试集覆盖优先于工作区覆盖），并且是软删除的，因此可以恢复。

## 测试用例与步骤

**测试用例**是核心的受管产物：一份有文档、有归属、可执行的测试。其关键字段：

| 字段 | 含义 |
|-------|---------|
| `public_id` | UI 中展示的、稳定且人类可读的标识符 |
| `title` | 人类可读的展示标题，是 UI 唯一渲染为标题的字段 |
| `slug` | 技术键：生成的测试函数名，用于把已发布的自动化匹配到该测试用例 |
| `name` | 兼容遗留的字段，也是发布时的幂等回退键 |
| `source` | 测试用例的来源：`MANUAL`、`AI`、`MCP`、`IMPORT`、`RECORDER`、`HEURISTIC_CRAWL` |
| `status` | `DRAFT`、`ACTIVE`、`STALE`、`DEPRECATED`、`ARCHIVED` |
| `priority` | `P0` 至 `P3` |
| `preconditions` | 该测试所假设的前置条件 |
| `automation_code` | 完整生成的测试源码，渲染在该测试用例的 Code 标签页中 |
| `last_run_*` | 最近一次执行的冗余结果：结果、时间、失败原因、耗时 |

测试用例还带有自由形式的**标签**和一个负责人。

每个测试用例包含有序的**步骤**。一个步骤是一个操作加一条预期：

- `action`：要做什么，用自然语言描述（"点击登录按钮"）。
- `expected`：预期结果，也就是断言要校验的内容。
- `code`：该步骤可选的可执行代码。若存在，执行器会确定性地执行它。
- `data`：该步骤可选的结构化输入。
- `mcp_provider` 与 `target_kind`：由哪个 MCP 服务商执行该步骤，以及它触碰的是什么类型的目标（`FE_WEB`、`BE_REST`、`DATA` 等）。

步骤是否*可执行*是计算得出的，而非存储的。MCP 与执行要求工作区 LLM 已通过验证；纯 action 步骤会用它做运行时翻译。参见 [LLM 就绪状态](/docs/reference/llm-readiness/)。

:::note
由于路由是按步骤决定的，单个测试用例可以混用多个服务商：先通过 Postgres 服务商写入数据库，再通过 HTTP 服务商调用端点，最后通过 Playwright 服务商校验 UI，全部在同一次执行中完成。
:::

## 执行与执行步骤

**执行**是对一个或多个测试用例的一次运行。执行属于某个项目，并记录执行上下文：

- `public_id`（例如 `R-1004`），Web UI 按其路由。
- `branch`、`commit_sha` 和 `env`（预发布、生产等）。
- `trigger`：`MANUAL`、`SCHEDULED`、`CI_PUSH`、`CI_PR`、`WEBHOOK` 或 `AGENT`。
- `status`：`QUEUED`、`RUNNING`、`PASS`、`FAIL`、`CANCELLED` 或 `ERROR`。
- 步骤计数器：总数、通过数、失败数。

每次执行会展开为多条**执行步骤**，每个被执行的测试步骤一行，各自包含：

- 一个 `outcome`：`PASS`、`FAIL`、`SKIP`、`ERROR` 或 `PENDING`
- 时间信息（`started_at`、`completed_at`、`duration_ms`）
- 捕获的 `stdout` 与 `stderr`
- 失败时的 `error_message` 与 `error_stack`
- 归一化后的 MCP 输出状态快照，它驱动执行的回放视图

执行通过 API 创建（`POST /api/v1/runs`，或用 `POST /api/v1/suites/{suite_id}/run` 整个测试集一起跑），随后进入执行器队列；可以在排队中或运行中被取消，也可以按完全相同的选择重跑。

## 产物

**产物**是执行期间产生的文件，挂到产生它的执行步骤上。类型有：`SCREENSHOT`、`VIDEO`、`HAR`、`DOM_SNAPSHOT`、`CONSOLE_LOG`、`TRACE` 和 `CUSTOM`。每条记录都保存存储 URL、大小和 MIME 类型。

产物是 Divine 的证据层，并有独立页面：[产物证据](/docs/concepts/evidence/)。

## 缺陷

**缺陷**是一条 bug 记录，通常由失败的执行创建。缺陷位于工作区层级，可以关联到发现该 bug 的测试用例、暴露它的执行，以及它违反的需求。

| 字段 | 取值 |
|-------|--------|
| `severity` | `CRITICAL`、`HIGH`、`MEDIUM`、`LOW` |
| `status` | `OPEN`、`IN_PROGRESS`、`RESOLVED`、`CLOSED`、`WONT_FIX` |
| `agent_diagnosis_kind` | `REGRESSION`、`FLAKE`、`INFRA`、`SPEC_DRIFT` 或 `MANUAL_TRIAGE` |

在没有 LLM 的情况下，失败的执行会登记基于规则的缺陷，并标记为需人工分诊。配置了 LLM 之后，诊断可以对失败进行分类，并附上带置信度评分的根因叙述。

缺陷可以镜像到你的问题跟踪系统：**外部问题**记录保存 Jira、Linear 或 GitHub 中的对应条目，并在多次同步之间保持链接稳定。

## 需求与可追溯性

**需求**代表应用必须做到的一件事，包含标题、描述，以及一个可选的来源链接（PRD 章节、工单 URL）。需求属于某个项目。

可追溯性是一张需求与测试用例之间的关联表：一条需求可以由多个测试用例覆盖，一个测试用例也可以覆盖多条需求。缺陷同样可以引用需求。三者合起来闭合了仪表盘所渲染的**可追溯性矩阵**：需求、覆盖它的测试用例、它们的最新结果，以及任何未关闭的缺陷。

## 仪表盘展示什么

仪表盘的每个区域都直接对应上述实体：

| 界面 | 数据来源 |
|--------|-----------|
| Dashboard | 对执行与缺陷的聚合：通过率、就绪程度 |
| Projects、Suites、Cases | 项目、测试集、测试用例；测试用例详情包含步骤、产物证据和生成代码三个标签页 |
| Runs | 执行与执行步骤，含通过 WebSocket 推送的实时状态、日志、录像，以及一条汇总栏（进行中、今日、通过、失败） |
| Defects | 缺陷及其外部问题 |
| Traceability | 需求以及需求到测试用例的关联 |
| Integrations | 集成记录（GitHub、GitLab、Jira、Slack）与 MCP 服务商注册表 |
| Settings | 工作区、成员、LLM 配置、自主度、API key |

REST API 呈现相同的形态：每个实体都有自己的路由（项目、测试集、测试用例、执行、缺陷、需求、分析、MCP 服务商、LLM 配置等等）。参见 [API 参考](/docs/reference/api/)。

## 标识符

每个面向用户的实体都有两个标识符：

- 一个内部主键，用于 API 路径和外键
- 一个 `public_id`，即 UI 中展示的短而稳定的标识符（执行形如 `R-1004`）

执行相关端点接受两种形式，因此从仪表盘复制的链接可以直接对 API 使用。

## 下一步

- [产物证据](/docs/concepts/evidence/)：产物里有什么，以及如何取回
- [Divine 的工作原理](/docs/concepts/how-it-works/)：填充这一切的流水线
- [LLM 就绪状态](/docs/reference/llm-readiness/)：MCP 与执行何时启用
