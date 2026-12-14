# docs/PRODUCT.md

> Divine 各屏幕的愿景、角色画像与范围。为新功能写代码之前，先读这里。

> ℹ️ **愿景文档 —— 描述完整的 v1.0+ 产品。** [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md) 中的当前就绪状态契约，取代本文档后文出现的历史层级表述。
>
> OSS pivot（2026-05-26）：Divine 现在是**开源自托管、BYO-LLM**。

---

## 1. 愿景

> **「QA 不是瓶颈，而是加速器。你的技术栈、你的 LLM、你的数据。」**

**Divine 是一个开源、可自托管的测试平台：手工 TCM 不需要任何 LLM 即可工作；MCP 执行、执行记录与 AI 功能，在工作区保存并校验自己的 LLM 服务商之后激活（Anthropic、OpenAI、Gemini、Ollama、llama.cpp……经 LiteLLM）。**

通用的 MCP-as-plugin 意味着 Divine 能覆盖更广的目标：它可测试 API（HTTP/GraphQL/gRPC）、前端（Playwright/browser-use）、移动端（Appium）、数据库（Postgres/Mongo/MySQL）、基础设施（Kubernetes），或用户安装的任意 MCP 服务器。不只是浏览器。

**一个自托管产品，三种 LLM 就绪状态：**

| 状态 | 触发条件 | 可用能力 |
|------|---------|-------------|
| `not_configured` | 工作区没有生效的服务商 | 登录、设置、手工 TCM |
| `validation_required` | 服务商已保存或已改动 | 登录、设置、手工 TCM；可做连接测试 |
| `ready` | 连接测试成功 | MCP、执行与 AI 功能 |

服务商部署位置不改变产品面。**Divine Cloud** 是
未来的托管协作服务，**即将推出**；它不是一个 LLM 层级。

产出：**上市时间（TTM）** 下降、**发布信心** 上升、**QA 团队聚焦于策略**，且全程没有 SaaS 锁定，也不把数据送出监管边界。

竞争定位（简述 —— 完整矩阵见备忘录 §1）：
- **对比 TestRail/Zephyr** —— Divine 在手工 TCM 之上加了通用 MCP 执行器与可追溯性。免费 + 开源。
- **对比裸 Playwright** —— Divine 使用 Playwright（经 MCP），但加了 TCM 层 + 可追溯性 + 多目标（不只浏览器）。
- **对比托管式 AI 测试服务** —— Divine 是 BYO-LLM、自托管，并用通用 MCP 插件覆盖 API/DB/基础设施/移动端目标，而不只是浏览器测试。

---

## 2. 四大产品支柱

### 可追溯性（双向）
每个缺陷都链接到测试用例，每个测试用例都链接到需求，每个需求都能追溯到源代码。没有「测过了但不知道测的是什么」。在每个层级都可用 —— 无需 LLM。

### 敏捷性
CI/CD 流水线、MCP 执行器与仪表盘之间实时同步。执行结果在完成后 1 秒内出现。在有 AI 的层级：工程师还没读日志，缺陷已在 Jira 中开好；在 ZERO 层级：缺陷在 5 秒内带着基于规则的分诊提示开好。

### 智能（感知层级）
ZERO 层级**依然聪明**：确定性分类器（目标识别、MCP 路由、不稳定用例模式匹配器）+ 3 个确定性生成器（OpenAPI / 浏览器录制器 / URL 爬虫）。LOCAL/CLOUD 层级增加智能体生成（PRD → 用例）、语义 URL 爬取、MCP 工具发现、带置信度 + 证据的 AI 诊断。智能随能力提升，不是二元开关。

### 可插拔（通用 MCP-as-plugin）
每个 MCP 服务器都成为一个测试插件。用户安装任意 MCP 服务器 → Divine 就能用。内置随包提供：`api-mcp`、`playwright-mcp`、`browser-use-mcp`、`postgres-mcp`、`mongo-mcp`、`mysql-mcp`、`graphql-mcp`、`grpc-mcp`、`appium-mcp`、`kubernetes-mcp`。自定义 MCP 通过 设置 → 集成 → MCP 服务器。可离线隔离自托管。通过 LiteLLM 路由自带 LLM。任何一层都没有厂商锁定（TCM、执行器、LLM、MCP、存储）。

另见：[MCP_PLUGINS.md](./MCP_PLUGINS.md)、[CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)。

---

## 3. 角色画像

### P1 —— 张敏，QA 负责人（主要）
- 6 年经验，在一家中型电商公司带 4 人 QA 团队
- 痛点：70% 的时间都耗在维护不稳定的手工测试用例上
- 目标：缩短编写时间，把精力放在测试策略与覆盖缺口上
- 典型层级：**CLOUD**（公司已习惯使用 Anthropic/OpenAI 的 Key）
- Divine 关键时刻：仪表盘、GenerateModal（目标优先）、缺陷自动同步、手工+AI 混合流程（旅程 F）

### P2 —— 李强，后端工程师（次要）
- 提交代码 → 想知道自己的 PR 能否安全合并
- 痛点：等手工 QA 批准，或在没有覆盖的情况下硬推
- 目标：从 CI 门禁获得即时反馈、跨层测试用例（DB + API + 前端）
- 典型层级：**CLOUD**（CI 流水线有 LLM 预算）
- Divine 关键时刻：测试执行（实时日志）、缺陷（AI 诊断）、可追溯性、混合 MCP 端到端（旅程 G）

### P3 —— 王丽，产品经理（第三）
- 想在周四发布前看到就绪状态
- 痛点：数据散落在 Jira、Notion、CI 里
- 目标：一页纸的发布健康快照
- 典型层级：**CLOUD**（只读，不配置 LLM）
- Divine 关键时刻：仪表盘（就绪度仪表）、分析、可追溯性

### P4 —— 陈建国，平台 / SRE 工程师**（新增 —— 受监管行业）**
- 8 年经验，任职于银行 / 金融科技 / 医疗 / 政府的基础设施团队 —— 合规优先
- 痛点：策略上禁止使用 SaaS 测试工具（PCI-DSS / HIPAA / 数据主权）；QA 团队只能用 Excel + 手工点击
- 目标：在隔离的 k8s 集群内自托管测试平台，**不允许任何形式的出站流量**；有一个需要 TCM 的 QA 团队；之后通过本地 Ollama 启用 AI
- 典型层级：初期 **ZERO**（手工 TCM + 确定性执行），试点后升级到 **LOCAL**（本地 GPU 上的 Ollama llama3.1 70B）
- Divine 关键时刻：通过 Helm 离线隔离安装（旅程 E）、MCP 服务器标签页（自定义 kubernetes-mcp 指向内部集群）、前 3 个月零 LLM 配置

### P5 —— 刘雅婷，独立开发者 / 小团队负责人**（新增 —— 起步预算）**
- 独立创始人或 2-3 人初创团队负责人；自力更生，反厂商锁定
- 痛点：TestRail（$30/用户/月）太贵；Playwright 太裸（无 TCM、无可追溯性、无分诊）
- 目标：一个免费的开源应用即提供 TCM + 自动化 + 浏览器录制器；只需要手工 + 浏览器流程
- 典型层级：永久 **ZERO**（没有 LLM Key 预算），或 **CLOUD** 点用（Groq 免费额度偶尔生成）
- Divine 关键时刻：笔记本上 docker-compose 一条命令起服务、手工 TCM 编写、浏览器录制器生成器、Crawl URL 生成器，若有额度则用 Groq 点用于 PRD 生成

---

## 4. 主要用户旅程

### 旅程 A —— 从 PRD 生成（P1）
1. 张敏 打开**测试用例** → 点击 **「用 AI 生成」**
2. 选择来源：**从需求** → 粘贴一段 PRD
3. 点击**生成** → 智能体在约 3 秒内流式产出 5 个测试用例
4. 张敏 审阅，编辑第 5 步，点击**加入测试集**
5. 测试用例被保存，并自动链接到来源需求

**成功指标：** 编写时间比手工方式降低 80%

### 旅程 B —— 爬取前端 URL（P1/P2）
1. 张敏 点击 **「用 AI 生成」** → **从前端 URL**
2. 输入 `https://app.divine.io`，设置深度 = 3，认证 = OAuth
3. Divine MCP 浏览器探索路由，识别可交互流程
4. 智能体起草 12 个端到端测试用例 —— 张敏 挑选保留 8 个
5. 测试用例自动打标 `source: mcp`

**成功指标：** 无需人工干预即可达到 URL 路由覆盖率 > 80%

### 旅程 C —— 失败测试 → 自动缺陷（P2）
1. 李强 向 `feat/oauth` 推送一个提交
2. GitHub Actions 通过 webhook 触发一次 Divine 执行
3. 测试 TC-1045 在第 5 步失败 —— 智能体捕获产物
4. 智能体分析根因，**创建 Jira 工单 SUIT-1284**，包含：
   - 堆栈跟踪
   - 建议修复（提交 + 行号）
   - 关联的测试用例 + 需求
5. Slack 通知发到 `#qa-alerts` 频道
6. 李强 打开 Jira → 一键应用补丁 → 经 Divine 重跑 → 通过

**成功指标：** 从失败到缺陷归档 < 30 秒

### 旅程 D —— 发布就绪检查（P3）
1. 王丽 在周三下午打开**仪表盘**
2. 看到**就绪度仪表：86%** —— 有 2 个阻塞项
3. 点击**分析** → 下钻到通过率趋势、不稳定用例
4. 决策：推迟发布，或今天修补 SUIT-1284

**成功指标：** 在 5 分钟内、无需询问团队即可做出发布决策

### 旅程 E —— 离线隔离安装（P4）**新增**
1. 陈建国 把 Divine Helm chart（`oci://ghcr.io/divine/divine`）拉到银行内部的产物仓库
2. 编辑 `values.yaml`：`tier=zero`、`embeddings.backend=none`、镜像从内部镜像站拉取、ingress 使用内部 CA
3. 在隔离的 k8s 集群中部署（无互联网）：`helm install divine ./divine -n testing -f values.yaml`
4. 应用启动 → 层级解析 = ZERO；能力 `/capabilities` 返回 AI 功能关闭
5. 陈建国 用内部仓库的 OpenAPI 规格做种子（curl 或导入 UI）→ 确定性 OpenAPI 生成器产出约 120 个契约测试
6. QA 团队通过随包的 `api-mcp` 执行契约测试 → 全绿
7. （第 3 个月）基础设施团队在内部 GPU 节点上部署 Ollama → 陈建国 更新 `values.yaml` 的 `tier=local`，设置 `llm.provider=ollama`、`llm.base_url=http://ollama.internal:11434` → 升级层级 → AI 功能激活，仍然零出站流量

**成功指标：**
- 安装到首个测试 < 30 分钟
- 零出站网络请求（通过出口策略 + 审计验证）
- 合规审计员满意（数据不出集群、静态加密、所有密钥 AES-GCM）

### 旅程 F —— 手工+AI 的混合演进（P1）**新增**
1. **第 1 天（ZERO）：** 张敏 在没有 LLM Key 的情况启动 docker-compose。打开测试用例 → 为登录流程写 5 个手工测试用例。打开浏览器录制器生成器 → 手工录制 3 个结算流程 → 保存为测试用例（source=`recorder`）
2. 通过 Playwright MCP 执行这些用例 —— 全绿。张敏 很满意，可追溯性可用，缺陷归档仍是手工的。
3. **第 14 天：** 管理员（或 张敏）通过 设置 → LLM 配置 LLM Key（Anthropic Claude Sonnet 4.5）
4. 层级解析更新 → CLOUD。顶栏 `<TierBadge>` 由 ZERO → CLOUD 紫色翻转。弹窗：「AI 现已可用。选择起始模式：[助手（推荐）] [半自动]」→ 张敏 选择助手模式。
5. 既有的 8 个手工用例原样保留 —— 无需迁移，不会破坏。
6. 张敏 在其中一个测试用例上点击「AI：建议边界用例」→ 智能体生成 10 个候选边界用例，状态为 DRAFT（助手模式 = 每个都内联展示待批准）
7. 张敏 审阅：批准 7 个，拒绝 3 个。已批准的用例以 source=`ai` 保存，并通过 `derivedFromCaseId` 链接到父用例。
8. 既有流程与新 AI 生成的流程共存。一起执行 → 混合报告，AI 用例带紫色来源标签。

**成功指标：**
- 渐进式采用：层级升级不破坏既有数据
- 采用速度：层级升级后 5 分钟内即用到 AI 功能
- 审批摩擦可接受：每个用例审阅 < 30 秒

### 旅程 G —— 混合 MCP 端到端测试（P2）**新增**
1. 李强 需要一个触及 DB + API + 前端的端到端结算流程测试
2. 打开测试用例 → 新建用例「结算正常路径」
3. **步骤 1** —— action=「写入测试订单数据」，mcpProvider=`postgres-mcp`，代码（Monaco）：`INSERT INTO orders (...) VALUES (...);`
4. **步骤 2** —— action=「以测试用户登录」，mcpProvider=`api-http-mcp`，代码：`POST /auth/login {email, password}` → 断言 200 并捕获 token
5. **步骤 3** —— action=「加入购物车并结算」，mcpProvider=`playwright-mcp`，代码：Playwright 脚本 `await page.goto(...); await page.click(...);`
6. **步骤 4** —— action=「校验订单已创建」，mcpProvider=`api-http-mcp`，代码：`GET /orders/:id` → 断言 status=`pending`
7. **步骤 5** —— action=「校验 DB 状态」，mcpProvider=`postgres-mcp`，代码：`SELECT * FROM orders WHERE id=...` → 断言行存在且正确
8. **步骤 6** —— action=「清理」，mcpProvider=`postgres-mcp`，代码：`DELETE FROM orders WHERE ...`
9. 保存用例 → 头部显示 `Mixed MCP: postgres-mcp + api-http-mcp + playwright-mcp` 标签
10. 执行该用例 → 执行器依次编排 3 个 MCP 服务商，单一 trace、单一产物包、单一缺陷（若任一环节失败）

**成功指标：**
- 单个测试用例在一次 trace 中跨越 **3 个不同的 MCP 服务商**
- **只做浏览器的工具无法做到这一点** —— Divine 的杀手级差异点
- 每个跨层测试用例的搭建时间：< 10 分钟（对比 Postman + Cypress + 手工 SQL 的数天）

---

## 5. 各屏幕范围（对齐设计稿，受能力门禁约束）

> 所有屏幕都尊重层级。能力门禁用 ⚙️ 标注。组件细节与逐元素门禁见 [UI_SPEC.md](./UI_SPEC.md)。

### 5.1 仪表盘（`/dashboard`）
**目的：** 在 10 秒内给出工作区健康快照。

组件：
- 4 张 KPI 卡：今日执行数、通过率、平均耗时、活跃 MCP 智能体
- 通过率图表（11 天趋势）
- 按测试集的覆盖率（进度条）
- 最近执行（最近 5 次）
- 智能体活动流（最近 30 分钟）—— ⚙️ 在 ZERO 层级展示手工 + 录制器活动；在 LOCAL/CLOUD 增加 AI 事件
- 发布就绪卡片（仪表 + 检查清单）
- ⚙️ 顶部 **ZERO 横幅**：「正在以手工模式运行。AI 功能已关闭。[启用 AI →]」（可关闭）

**M1 范围外：** 自定义 KPI 构建器、可保存筛选器。

### 5.2 收件箱（`/inbox`）
**目的：** 需要关注的条目队列。

条目类型：
- 部署门禁失败（所有层级）
- 手工执行失败（所有层级）
- MCP 健康告警（所有层级）
- 不稳定用例提升请求（所有层级 —— 基于统计规则）
- ⚙️ AI 生成的测试用例待批准（仅助手模式）
- ⚙️ 自动诊断待审阅（仅助手模式）
- ⚙️ AI 修复 PR 待合并（auto 模式，v1.x）

### 5.3 测试用例（`/cases`）
**目的：** 浏览 + 编辑 + 生成测试用例。

布局：
- 左侧树（测试集 + 用例），筛选
- 右侧详情面板：头部（徽标、操作）、元数据、**步骤编辑器**（带 Monaco 代码字段、mcpProvider 下拉、拖拽手柄重排）
- 顶部标签：全部 / 手工 / **AI**（⚙️ 在 ZERO 层级隐藏）/ MCP / 失败中
- **分裂按钮**「生成」—— 打开 **GenerateModal**；下拉项：生成（AI ⚙️）、从 OpenAPI 生成、从浏览器录制、爬取 URL

**GenerateModal —— 5 步目标优先流程：**
1. **你在测什么？** —— 6 张卡片：后端 API / 前端 Web / 移动端 / 数据库 / 基础设施 / 混合 PRD 驱动（⚙️）/ 自定义 MCP
2. **来源输入**（取决于目标）
3. **MCP 服务商** 依路由表自动选择，允许覆盖
4. **策略** —— 确定性（默认 ZERO，始终可用）/ AI 增强 ⚙️ / 仅 AI ⚙️
5. **审阅** —— 流式用例列表，带复选框 + 内联编辑；底部显示 AI 策略的成本预估

**确定性生成器（始终可用，包括 ZERO）：**
- OpenAPI 生成器
- 浏览器录制器
- 启发式 URL 爬虫

### 5.4 测试执行（`/runs`）
**目的：** 实时 + 历史执行。

布局：
- 顶部摘要：活跃数、今日通过/失败/耗时
- 左侧：执行列表，带进度条
- 右侧：执行详情（日志流、步骤、产物、浏览器预览、网络）
- 步骤列表中显示**每步的 MCP 服务商**（带服务商名称与健康点的标签）
- 一次执行使用 ≥2 个不同服务商时，执行头部显示**混合 MCP 指示器**
- ⚙️ 每次执行底部 **`<CostChip>`** 显示 token + 花费（ZERO 层级隐藏）

### 5.5 缺陷（`/defects`）
**目的：** 分诊失败，同步到 Jira（或经 MCP 插件同步到内部跟踪器）。

每个缺陷卡片：
- 严重度徽标、跟踪器 ID、存在时长
- 堆栈跟踪
- **诊断区块** —— 感知能力：
  - ⚙️ **LOCAL/CLOUD：**「智能体诊断」—— AI 生成的根因 + 置信度 + 证据（紫色卡片）
  - **ZERO：**「需要手工分诊」—— 基于规则的提示（灰色卡片）：「疑似不稳定 —— 断言超时」/「疑似回归 —— 同一步骤昨天通过」/「网络错误 —— 非 2xx 响应」/「未分类」
- 关联的测试用例 + 执行 + 组件 + 处理人

### 5.6 分析（`/analytics`）
**目的：** 趋势 + 诊断。

组件：
- 3 个仪表：发布就绪度、覆盖率、通过率
- 通过率趋势
- 不稳定用例列表（前 5）
- 执行热力图（14 天 × 小时）
- ⚙️（v1.x）按服务商、按类型（生成/诊断/翻译）的成本趋势

### 5.7 可追溯性（`/trace`）
**目的：** 需求 ↔ 测试 ↔ 缺陷 矩阵。

三列网格，点击某需求时高亮关联项。在每个层级都可用。ZERO 层级的来源导入：粘贴 PRD / 导入 OpenAPI / Linear 连接器（确定性）。在 LOCAL/CLOUD 增加 AI 导入 ⚙️。

### 5.8 集成（`/integrations`）
**目的：** 连接/配置外部工具。

标签页：
- 全部
- CI/CD（GitHub Actions、GitLab、Jenkins、CircleCI）
- 议题跟踪（Jira、Linear、GitHub Issues）
- 通知（Slack、Discord、Email/SMTP、Webhook）
- **MCP 服务器** ⭐ —— 随包提供（只读）+ 自定义（增删改查）、健康点、「测试连接」、按服务商的工具子标签（开发模式）、按 target_kind 的**路由配置拖拽** 
- API 发现（OpenAPI 扫描器、GraphQL introspection）

随包 MCP 分类（取代 pivot 前文档中的逐项列举）：
- 浏览器：`playwright-mcp`、`browser-use-mcp`
- API：`api-http-mcp`、`graphql-mcp`、`grpc-mcp`
- 数据：`postgres-mcp`、`mongo-mcp`、`mysql-mcp`
- 基础设施：`kubernetes-mcp`
- 移动端：`appium-mcp`
- 自定义：用户自行添加

### 5.9 文档与规格（`/docs`）
**目的：** 管理生成器为产出测试用例而读取的来源。

来源类型：OpenAPI、PRD 粘贴/Notion、前端爬取结果、Linear 用户故事。
- ZERO：通过 FTS（Postgres 全文搜索）索引 —— 仅关键词搜索
- ⚙️ LOCAL/CLOUD 且 embeddings 后端 != none：语义搜索 + RAG

### 5.10 设置 → LLM（`/settings/llm`）**新增**
**目的：** 配置 BYO LLM 服务商；这是把层级从 ZERO 升级到 LOCAL/CLOUD 的**唯一**途径。

组件（见 UI_SPEC.md §3.7.5）：
- 服务商下拉（经 LiteLLM 分 云端 / 本地 两组）
- API Key（只写，静态 AES-GCM 加密）
- 模型选择（按服务商动态）
- 高级：temperature / max_tokens / base_url 覆盖
- 「测试连接」按钮（返回延迟 + 首 token 时间）
- 保存 → 触发层级解析 + 可选的自主度升级提示
- 「重置为 ZERO」破坏性操作

在每个层级都始终可用（它正是用户离开 ZERO 的方式）。

### 5.11 设置 → 自动化（`/settings/automation`）**新增**
**目的：** 设置每个工作区的自主度级别。

组件（见 UI_SPEC.md §3.7.6、AUTONOMY.md）：
- 4 个级别的单选：manual / assist / semi_auto / auto，附说明 + 行为要点
- 按层级默认：ZERO=manual（锁定），LOCAL/CLOUD 首次会话=assist
- 可折叠的逐功能覆盖（P0-P3 自动批准矩阵、重试策略、自动关闭不稳定用例）
- 审计日志链接
- 把 assist → semi_auto/auto 升级需要键入确认

⚙️ 在 ZERO 层级隐藏（自主度强制为 manual；无 UI 选择）。

### 5.12 设置 → MCP 路由（`/settings/mcp-routing`）**新增**
**目的：** 为每个 target_kind 设置默认 MCP 服务商。

组件：
- 表格：行 = target_kinds（BE_REST、BE_GRAPHQL、BE_GRPC、FE_WEB、FE_MOBILE、DATA、INFRA、CUSTOM）
- 每行：可兼容服务商的有序列表，可拖拽（首选 → 兜底）
- 列表首位 = GenerateModal 第 3 步中默认选中的服务商
- 通过 PUT `/mcp/routing` 持久化
- 在每个层级都始终可用

---

## 6. 非功能需求

| 方面 | 目标 |
|-------|--------|
| 页面加载（冷启动） | < 1.5s TTI（首次绘制后的 SPA） |
| FastAPI 冷启动 | < 5s（容器就绪可服务） |
| WebSocket / SSE 延迟（执行更新） | < 500ms |
| 智能体生成（5 个用例） | < 8s（CLOUD），< 20s（LOCAL，消费级 GPU） |
| 确定性 OpenAPI 生成（10 个操作） | < 1s |
| MCP 浏览器冷启动 | < 6s |
| 并发 MCP 会话 | 每工作区默认 16，可配置 |
| **认证** | OAuth（Google / GitHub）+ 邮箱/密码 + Bearer token；**SSO 可选，经 OIDC**（Keycloak、Authentik、Okta）—— 取代强制 SSO 的假设 |
| 审计日志 | 默认保留 1 年，可导出，保留期可配置 |
| 数据驻留 | **由用户决定**（自托管，部署在合规允许的任何地方）—— 无硬编码区域 |
| **离线隔离部署** | ✓ 支持：ZERO 层级 + 随包 MCP + 可选的本地 Ollama 达到 LOCAL |
| 部署目标 | **Helm chart** 用于 k8s 生产；**docker-compose** 用于笔记本 / VPS / 单机 |
| 层级解析 | 启动时解析，**按进程缓存、不可变**；无逐请求的能力检查开销 |
| 静态加密 | 所有存储的密钥（LLM Key、MCP 密钥、OAuth token）使用 AES-GCM |
| 遥测 | OpenTelemetry trace、Prometheus `/metrics`、Sentry 可选；无内置回传 |

---

## 7. 我们**不会**构建的东西（反范围）

- ❌ **原生移动应用** —— 仅 Web 响应式
- ❌ **TestLink 式的手工测试计划 / 结构化测试** —— 聚焦自动化 + 轻量 TCM
- ❌ **性能 / 负载测试** —— 使用 k6 / Artillery（经 webhook 集成）
- ❌ **安全扫描** —— 使用 Snyk / Trivy / OWASP ZAP（经 webhook 集成）
- ❌ **托管 SaaS 版本（由 Divine 团队运营）** —— 只做纯开源自托管。社区成员可以为自己的客户托管他们自己的 SaaS；我们不做。
- ❌ **核心数据层支持多数据库（MySQL / SQLite / Mongo）** —— **v1.0 只支持 Postgres**（为了速度；pgvector + FTS + JSON 都已具备）。注意：这里指的是 Divine **自身的数据**；用户的测试目标可以是任何东西（用于测试用户数据库的 postgres-mcp/mongo-mcp/mysql-mcp 仍然支持）。
- ❌ **通用智能体框架**（autoGPT 风格、多用途）—— Divine 是**测试专用**的。LangGraph 状态机是测试形状的（生成 / 执行 / 诊断 / 对话），不是任意用途。
- ❌ **TypeScript 后端** —— Python 生态（LiteLLM、LangGraph、MCP Python SDK、browser-use）在 AI/智能体工作上更成熟
- ❌ **Next.js SSR 前端** —— 用 Vite 做自托管友好的 SPA（生产环境无 Node 运行时，由 nginx 提供服务）

注意：**浏览器录制器**此前在反范围中；现在**属于范围内**，因为它经 Playwright/browser-use MCP 工作（确定性生成器）。已从反范围列表中移除。

完整的 OSS v1.0 反范围理由见设计备忘录 §13。
