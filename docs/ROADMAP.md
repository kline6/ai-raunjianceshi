# docs/ROADMAP.md

> Divine OSS 的里程碑。手工 TCM 无需 LLM 即可工作；MCP 执行与执行记录要求工作区 LLM 已通过校验。每个 PR 引用一条验收标准（`Closes #M2-3`）。在同一里程碑内按顺序推进。

> **2026-09-17 产品 pivot（当前契约）：** ZERO / LOCAL / CLOUD 能力层级与 MCP sampling 已移除。服务商部署位置不再改变产品行为。MCP 使用 `DIVINE_API_URL` + `DIVINE_API_KEY` 认证，校验 `llmStatus=ready`，并调用 `/llm/complete`。「Divine Cloud」现在仅指未来的托管协作服务（**即将推出**）；Enterprise 另行独立。下文的历史里程碑表述不覆盖本契约。

## 当前验收标准

- [x] **PIVOT-1** 用「工作区 LLM 已校验的就绪状态」取代能力层级与 MCP sampling；在没有 LLM 的情况下保留登录、设置与手工 TCM；对 MCP 与执行执行门禁；把 Cloud 保留给托管协作。

交叉引用：[PRODUCT.md](./PRODUCT.md)、[ARCHITECTURE.md](./ARCHITECTURE.md)、[CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)、[MCP_PLUGINS.md](./MCP_PLUGINS.md)、[AUTONOMY.md](./AUTONOMY.md)、[GENERATORS.md](./GENERATORS.md)、[DEPLOYMENT.md](./DEPLOYMENT.md)。

> **📌 使用方式（单一入口）。** 本文件 = 继续推进功能工作的唯一入口。流程：(1) 在当前活跃里程碑中找到第一条尚未 `[x]` 的验收标准；(2) 带「已交付 / tag」说明的 `[x]` 条目 = 已完成，跳过；(3) 仅当该条目需要时才打开其他规范文档（见 CLAUDE.md §2.1 的表格）—— 不要预先通读所有文档；(4) 若 ROADMAP 与某规范冲突，以 ROADMAP 为准。每份规范文档顶部都有构建状态横幅（已构建 vs M2–M4 规范）。

---

## 阶段

- **v1.0** = M0 → M4。公开 OSS 发布就绪、BYO-LLM 集成、SDK/CLI。
- **v1.x** = M5 → M9。产品打磨与托管 Cloud 协作规划。
- **v2.x** = M10 → M16。测试智能与智能体功能。

---

# v1.0

---

## M0 — OSS 骨架（1–2 周）

**目标：** 仓库可启动。暂无功能，只有 monorepo 基础 + 启动序列。

### 验收标准

- [x] **M0-1** Monorepo：Python 用 `uv` workspace（`apps/api`、`apps/runner`、`packages/agent`、`packages/db`、`packages/mcp`、`packages/shared`、`packages/core`）；前端用 `pnpm` workspace（`apps/web`）（已交付于 `e37c486` / tag `v0.1.0-m0`）
- [x] **M0-2** Lint/format/typecheck：ruff + mypy strict（Python）、tsc + eslint + prettier（TS）；pre-commit 钩子生效（已交付于 `ba03eb2` / tag `v0.1.0-m0`）
- [x] **M0-3** `apps/web` 的 Vite 6 + React 19 启动到「Divine」页面，加载 shadcn/ui + Tailwind 4 + Geist 字体（已交付于 `6c9b47c` / tag `v0.1.0-m0`）
- [x] **M0-4** `apps/api` 的 FastAPI 启动；`GET /health` 返回 `{ status: "ok" }`；`GET /capabilities` 返回 `{ tier: "ZERO", autonomy: "manual", llm_provider: null }`（已交付于 `4b1db50` + `f22931d` / tag `v0.1.0-m0`）
- [x] **M0-5** Docker Compose：本地开发用 postgres-16 + pgvector、redis、minio（已交付于 `74d74be` / tag `v0.1.0-m0`）
- [x] **M0-6** SQLAlchemy 2 async + Alembic 初始迁移已应用（schema 暂空，M1 填充）（已交付于 `95d5523` / tag `v0.1.0-m0`）
- [x] **M0-7** **仅最小种子：** 创建根工作区 `示例零售` 与 **1 个用户**（工作区属主）—— 无项目、无测试集、无用例、无集成。完整种子（测试集/用例/执行/缺陷/需求/集成）**推迟到 M1a** —— 见下文 [`M1a-9`](#m1)。理由：完整 schema（projects、suites、cases、runs、defects、requirements、integrations）要到 M1a 才落地；在 M0 阶段，插入 1 行工作区就足以验证引擎/迁移流水线。（已交付于 `f8551a7` / tag `v0.1.0-m0`）
- [x] **M0-8** FastAPI-Users 支持邮箱/密码 + Google OAuth；登录后重定向到 `/dashboard`（已交付于 `46f910b` + `41984ab` / tag `v0.1.0-m0`）
- [x] **M0-9** GitHub Actions CI：ruff + mypy + pytest + tsc + vitest + 按服务构建 Docker 镜像（已交付于 `e9f381d` / tag `v0.1.0-m0`）
- [x] **M0-10** `docker compose up` 拉起整套栈（api + web + runner + pg + redis + minio）—— 一条命令可启动（已交付于 `c67954f` / tag `v0.1.0-m0`）
- [x] **M0-11** `infra/helm/divine/` 中的 Helm chart 骨架通过 `helm lint`（已交付于 `5464569` / tag `v0.1.0-m0`）

### 完成定义

`git clone` → `cp .env.example .env` → `docker compose up -d` → 打开 `localhost:3000` → 登录 → 空仪表盘出现，顶栏带 **ZERO** 徽标。无功能，无 LLM 调用。

---

## M1 — ZERO 模式端到端（3 周）

**目标：** ZERO 层级完全可用。手工 TCM + 经 MCP 的确定性执行 + 基于规则的缺陷归档。**尚无任何 LLM 代码。** 目标：ZERO 模式已是一个称职的 TestRail+Playwright 替代品。

### 验收标准

### M1a — 只读 TCM REST

#### 种子（完整）

- [x] **M1a-9** 完整幂等种子（`uv run python -m packages.db.seed`）构建工作区 **示例零售**，含 **1 名属主 + 2 名成员、1 个项目、4 个测试集、18 个用例、5 次执行、3 个缺陷、6 条需求、9 个集成**（按已交付的种类：`GITHUB` 已连接、`JIRA` 已连接、`SLACK` 未连接、`LINEAR` 未连接、`JENKINS` 未连接、`MCP_BROWSER_USE` 未连接、`MCP_PLAYWRIGHT` 已连接、`MCP_API` 已连接、`MCP_POSTGRES` 未连接）。在已有数据的库上可干净重放（`INSERT … ON CONFLICT DO NOTHING`）。继承 M0-7 推迟的工作。源码：[`packages/db/src/divine_db/seed.py`](../packages/db/src/divine_db/seed.py)。规范：[DATA_MODEL.md §11](./DATA_MODEL.md#11-seed-data)。（已交付于 `05f171e` / tag `v0.2.0-m1a`）

### M1b — 只读外壳 + 屏幕

#### 外壳 + 只读视图（受能力门禁约束）

- [x] **M1-1** 侧边栏，含导航项 + 当前路由高亮 + 工作区切换器（已交付于 `80236c3` / tag `v0.3.0-m1b`）
- [x] **M1-2** 顶栏，含动态面包屑 + 层级徽标（`ZERO`）+ ⌘K 搜索面板（已交付于 `6a88bfe` / tag `v0.3.0-m1b`）
- [x] **M1-3** AI 面板组件存在，但在 ZERO 层级**通过 `<Gated feature="ai_panel">` 隐藏**（已交付于 `ec003ed` / tag `v0.3.0-m1b`）
- [x] **M1-4** 仪表盘：KPI、通过率图表、覆盖率条、最近执行、就绪度仪表（全部来自 API）（已交付于 `fe478d2` / tag `v0.3.0-m1b`）
- [x] **M1-5** 测试用例列表 + 树 + 详情面板（只读模式）（已交付于 `591feea` / tag `v0.3.0-m1b`）
- [x] **M1-6** 测试执行列表 + 详情面板 + 日志查看器（已交付于 `364ad6a` / tag `v0.3.0-m1b`）
- [x] **M1-7** 缺陷列表与卡片（已交付于 `f0d4e7a` / tag `v0.3.0-m1b`）
- [x] **M1-8** 分析页，含仪表 + 通过率趋势 + 不稳定用例列表 + 热力图（已交付于 `d5ea096` / tag `v0.3.0-m1b`）
- [x] **M1-9** 可追溯性矩阵（三列）（已交付于 `c66d7b7` / tag `v0.3.0-m1b`）
- [x] **M1-10** 集成网格（已交付于 `1aacb72` / tag `v0.3.0-m1b`）
- [x] **M1-11** 文档与规格网格（已交付于 `8746302` / tag `v0.3.0-m1b`）

### M1c — 执行器 + MCP 路由

#### 带 MCP 的执行器（仅确定性）

- [x] **M1-16** `packages/mcp` 注册表 + 客户端 + 连接池
- [x] **M1-17** 随包 MCP 服务商（v1.0 M1 至少 3 个）：`playwright-mcp`、`api-http-mcp`、`postgres-mcp`
- [x] **M1-18** ARQ worker（`apps/runner`）拉取执行任务，依据 `step.mcp_provider` 把每个步骤分派给正确的 MCP
- [x] **M1-19** WebSocket 日志流 + 逐步截图 + MinIO 产物上传（关闭 #221：面向自托管与 VPS 部署的自适应 S3/MinIO 流式网关，具备双认证能力 token、HTTP 206 范围读取与不可变缓存）
- [x] **M1-20** 执行取消 + 重跑（定时 cron 执行推迟到 M1d）

### M1d — 手工 TCM 写入 + 集成

#### 手工 TCM

- [x] **M1-12** 创建/编辑带步骤的测试用例（`action` + `code` + `mcp_provider` + `target_kind`）（已交付 / tag `v0.5.0-m1d` —— [`routers/test_cases.py`](../apps/api/src/divine_api/routers/test_cases.py) 的 POST/PATCH + 步骤增删改查）
- [x] **M1-13a** 用例软删除 + 撤销提示（已交付 / tag `v0.5.0-m1d` —— [`routers/test_cases.py`](../apps/api/src/divine_api/routers/test_cases.py) 中的软删除 + 恢复）
- [x] **M1-13b** 测试集级联软删除 + 撤销提示（已交付 / tag `v0.5.0-m1d` —— [`routers/suites.py`](../apps/api/src/divine_api/routers/suites.py)）
- [x] **M1-13c** 项目 + 需求软删除 + 撤销提示（已交付 / tag `v0.5.0-m1d` —— [`routers/projects.py`](../apps/api/src/divine_api/routers/projects.py)）
- [x] **M1-14** 通过 dnd-kit 拖拽重排步骤
- [x] **M1-15a** 批量端点后端（删除、移至测试集、改优先级）（已交付 / tag `v0.5.0-m1d` —— [`routers/test_cases.py`](../apps/api/src/divine_api/routers/test_cases.py) 中的 `POST /test-cases/bulk-update`）
- [x] **M1-15b** 批量操作吸底栏前端

#### 缺陷（无 AI）

- [x] **M1-21** 步骤失败 → 基于规则创建缺陷，分类为 `MANUAL_TRIAGE`（尚无诊断）（已交付 / tag `v0.5.0-m1d` —— [`services/defect_auto_filer.py`](../apps/api/src/divine_api/services/defect_auto_filer.py)）
- [x] **M1-22a** 集成增删改查 + 密钥（Jira / Linear / GitHub，经 OAuth 或 PAT）（已交付 / tag `v0.5.0-m1d` —— [`routers/integrations.py`](../apps/api/src/divine_api/routers/integrations.py)）
- [x] **M1-22b** 缺陷同步到外部 + webhook 接收端（缺陷产生时开一个工单）（已交付 / tag `v0.5.0-m1d` —— [`routers/defects.py`](../apps/api/src/divine_api/routers/defects.py) 中的 sync-external）
- [x] **M1-23** 缺陷状态流转（Open → In Progress → Resolved → Closed）（已交付 / tag `v0.5.0-m1d` —— [`routers/defects.py`](../apps/api/src/divine_api/routers/defects.py)）

#### 可追溯性 + 分析 + 集成

- [x] **M1-24** 需求增删改查 + 链接到用例（已交付 / tag `v0.5.0-m1d` —— [`routers/requirements.py`](../apps/api/src/divine_api/routers/requirements.py)）
- [x] **M1-25** 可追溯性矩阵功能完整（需求 ↔ 用例 ↔ 缺陷）（已交付 / tag `v0.5.0-m1d` —— [`routers/requirements.py`](../apps/api/src/divine_api/routers/requirements.py) 中的矩阵端点）
- [x] **M1-26** 分析：通过率、覆盖率、不稳定用例（基于规则：结果方差 > 20%）、热力图、就绪度（已交付 / tag `v0.5.0-m1d` —— [`routers/analytics.py`](../apps/api/src/divine_api/routers/analytics.py)）
- [x] **M1-27a** Slack 适配器（通知）（已交付 / tag `v0.5.0-m1d` —— [`integrations/slack_adapter.py`](../apps/api/src/divine_api/integrations/slack_adapter.py)）
- [x] **M1-27b** GitHub webhook（接收 PR 事件 → 触发执行）（已交付 / tag `v0.5.0-m1d` —— [`routers/webhooks.py`](../apps/api/src/divine_api/routers/webhooks.py)）
- [x] **M1-27c** GitLab webhook（接收 MR 事件 → 触发执行）（已交付 / tag `v0.5.0-m1d` —— [`routers/webhooks.py`](../apps/api/src/divine_api/routers/webhooks.py)）
- [x] **M1-27d** Jira webhook 回写同步（已交付 / tag `v0.5.0-m1d` —— [`routers/webhooks.py`](../apps/api/src/divine_api/routers/webhooks.py)）

#### 质量

- [x] **M1-28** 端到端测试（CI 中的 Playwright）覆盖黄金路径：登录 → 创建用例 → 执行 → 看结果（已交付 / tag `v0.5.0-m1d` —— [`apps/web/e2e/golden-path.spec.ts`](../apps/web/e2e/golden-path.spec.ts)）
- [x] **M1-29** 与原始 HTML 设计稿的视觉回归，每屏匹配度 ≥ 95%（已交付 / tag `v0.5.0-m1d` —— [`apps/web/e2e/visual-regression.spec.ts`](../apps/web/e2e/visual-regression.spec.ts)）
- [x] **M1-30** 所有屏幕的加载 + 空态 + 错误态（已交付 / tag `v0.5.0-m1d`）

### 完成定义

ZERO 层级部署 = 一个称职的 TestRail+Playwright 替代品。张敏 可以编写用例、经 MCP 执行、查看缺陷与可追溯性。**不进行任何 AI 与 LLM 调用。**

### M1e — 本地认证 + 仅邀请式入驻

#### 自托管账户管理

- [x] **M1e-1** 首次安装时从 `DIVINE_SUPERADMIN_EMAIL` + `DIVINE_SUPERADMIN_PASSWORD` 引导超级管理员，用户已存在时幂等。
- [x] **M1e-2** 密码登录为主；Google OAuth 保留为可选次要方式；公开的 `/auth/register` 已禁用。
- [x] **M1e-3** 有状态邀请：创建/列出/吊销/重发、token 哈希存储、ADMIN+ 门禁、原始链接仅返回一次。
- [x] **M1e-4** `/accept-invite` 公开路由创建用户 + 工作区成员关系 + 会话 cookie。
- [x] **M1e-5** 当前用户改密端点与 设置 -> 账户 流程；管理员重置后强制 `must_change_password`。
- [x] **M1e-6** 超级管理员重置密码返回一次性临时密码，仅存储密码哈希。
- [x] **M1e-7** 过渡期忘记密码流程：加密存储重置链接，供超级管理员审阅，直至 SMTP 就绪。
- [x] **M1e-8** 文档/OpenAPI 已更新，ZERO 模式的登录/邀请测试通过。
- [x] **M1e-9** 面向既有用户的站内邀请批准：邀请编辑器的邮箱自动补全确认账号已存在（精确匹配查询，不做目录检索）；被邀请者在收件箱看到他名下的待处理邀请（`WORKSPACE_INVITE`，第一种非 stub 类型），无需走 token/密码/「设置你的名字」的弯路即可批准/拒绝。对尚未注册的被邀请者，邮件链接流程不变。
- [x] **M1e-10** M1e-9 后续：邀请生命周期（创建/吊销/重发/接受）全程审计留痕；批准/拒绝会在工作区 WS 频道发布 `invitation.resolved`，使邀请方管理员的成员面板实时刷新；收件箱邀请卡片显示到期倒计时；成员面板完成 i18n。同时把剩余收件箱类型中的四种从线上结构 stub 提升为真实的、按工作区聚合的实现：`DEPLOY_GATE_FAIL`/`MANUAL_RUN_FAIL`（CI 与手工的 FAIL/ERROR 执行）、`MCP_HEALTH`（上报 `down` 的服务商）、`FLAKY_PROMOTION`（复用 M1-26 的不稳定规则 —— 表示「当前不稳定」，而非已持久化的状态迁移；此限制已记录）。`AGENT_GENERATION`/`AGENT_DIAGNOSIS` 仍为 stub，待 M1d/M2 的智能体事件聚合器。

### 完成定义

自托管安装无需 OAuth 即可运营：引导超级管理员用密码登录、通过可复制的链接邀请用户，用户可接受邀请并管理密码。**LLM/MCP 行为无变化。**

---

## M2 — 生成器 + MCP 插件扩展（3 周）

**目标：** 确定性生成器上线 + 自定义 MCP 注册端到端可用。仍然没有 LLM。

### 验收标准

#### 确定性生成器（在 ZERO 层级可用）

- [x] **M2-1** OpenAPI 生成器（`POST /generators/openapi`）—— 解析规格 → 按操作产出契约测试集（正常 + schema 校验 + 必填字段 + 认证负例）（`86d5de1`，已合入 `main`）
- [x] **M2-2** 浏览器录制器 —— 开始录制会话 → 用户演示 → 定稿 → 生成测试用例（使用 Playwright MCP 的录制特性）（`836327a` + 迁移 `0028`，已合入 `main`）
- [x] **M2-3** 启发式 URL 爬虫 —— BFS 深度 N、Faker 表单填充、点击按钮/链接 → 骨架冒烟用例（`4615fca`，已合入 `main`）
- [x] **M2-4** 目标分类器（`POST /generators/classify`）确定性 —— 输入 URL/规格 → `target_kind` + 建议的 MCP（`a20658d`，已合入 `main`）
- [x] **M2-5** 生成弹窗 UI，3 种确定性策略完整可用（`GenerateModal` 三步目标优先流程：OpenAPI + 爬虫经 SSE 流式输出，录制器 start→finalize；用例页的分裂按钮「生成」CTA；`generator-client.ts` + MSW handlers + vitest 全绿）

#### 通用 MCP 插件

- [x] **M2-6** MCP 服务商注册表增删改查 UI + API（`GET/POST/GET:id/PATCH/DELETE /mcp/providers`；内置项固定且只读；密钥只写）—— [`routers/mcp_providers.py`](../apps/api/src/divine_api/routers/mcp_providers.py) + 前端注册/编辑/删除弹窗
- [x] **M2-7** 自定义 MCP 服务器注册端到端 —— `POST /mcp/providers` 连接 + 握手 + `tools/list`，持久化工具目录 + 健康状态 + 固定信息（否则 `422 MCP_REGISTRATION_FAILED`）；`POST /mcp/providers/test-connection` 空跑 —— [`divine_mcp/discovery.py`](../packages/mcp/src/divine_mcp/discovery.py)
- [x] **M2-8** MCP 工具浏览器 —— `POST /:id/discover`（重跑 tools/list）+ `POST /:id/invoke`（ADMIN+ 门禁，审计留痕）；前端 Try-it 面板 + 重新发现
- [x] **M2-9** 按工作区可编辑的路由覆盖 —— `GET/PUT /mcp/routing`，落在 `workspace_capabilities.features_json.routing_overrides`（对已知且已启用的服务商做校验）；前端 RoutingEditor
- [x] **M2-10** 随包 MCP 扩展（增量）：`graphql-mcp`、`mysql-mcp`、`mongo-mcp`、`kubernetes-mcp`、`grpc-mcp`（进程内；驱动惰性导入；路由默认值已更新）
- [x] **M2-11** 混合 MCP 测试用例执行端到端验证 —— [`packages/mcp/tests/test_mixed_mcp_e2e.py`](../packages/mcp/tests/test_mixed_mcp_e2e.py)：写入 pg → 登录 api → 结算（stdio）→ 校验 api → 校验 db，经一个 `McpInvoker` 跨 3 个服务商

#### 导出

- [x] **M2-12** 测试代码导出（`GET /test-cases/:id/export?target=playwright|cypress|selenium`）—— 从 `step.code` 生成可运行脚本（已交付 —— [`services/code_export_service.py`](../apps/api/src/divine_api/services/code_export_service.py) 提供 playwright/cypress/selenium 脚手架；每次请求写一行 `code_exports`；端点在 [`routers/test_cases.py`](../apps/api/src/divine_api/routers/test_cases.py)）

### 完成定义

ZERO 层级可针对任何接入 MCP 的目标进行生成与测试。自定义 MCP 注册可用。混合 MCP 端到端演示全绿。

---

## M3 — LLM 层级：CLOUD 激活（4 周）

**目标：** BYO LLM Key。AI 生成 + 诊断 + 对话。自主度开关可用。

### 验收标准

#### LLM 基础

- [x] **M3-1** `packages/agent` 中的 LiteLLM 集成（100+ 服务商经 1 个客户端）—— [`providers/litellm_router.py`](../packages/agent/src/divine_agent/providers/litellm_router.py) + `base.py` Protocol + 确定性 `mock.py`；`litellm` 惰性导入（ZERO-safe）；`get_provider()` 工厂 + `to_litellm_model` 映射；测试在 [`test_providers.py`](../packages/agent/tests/test_providers.py)
- [x] **M3-2** `LLMConfig` 表 + 存储密钥的 AES-GCM 加密 + 设置 → LLM 页面（只写 Key 输入 + 测试连接）—— [`routers/llm_config.py`](../apps/api/src/divine_api/routers/llm_config.py)（GET/PUT/test/DELETE/models）+ [`services/llm_config_service.py`](../apps/api/src/divine_api/services/llm_config_service.py)（审计留痕，ADMIN+）；前端 [`LlmSettingsPanel.tsx`](../apps/web/src/components/settings/LlmSettingsPanel.tsx)（设置 → LLM 标签页）；密钥只写（仅 `apiKeyHint`）
- [x] **M3-2b** Sign in with ChatGPT 作为粘贴密钥之外的第二认证方式 —— [`chatgpt_oauth.py`](../packages/core/src/divine_core/chatgpt_oauth.py)（device-code + PKCE 协议）+ [`chatgpt_oauth_service.py`](../apps/api/src/divine_api/services/chatgpt_oauth_service.py)（流程状态、token 刷新）+ `/llm-config/chatgpt/login` 下 4 个路由；`llm_configs.auth_method` / `oauth_tokens_encrypted`（迁移 `0049`）；`LlmSettingsPanel.tsx` 中的认证方式切换（现在按服务商，位于服务商下拉之下）。两种凭据模式均已接线：`api_key` 用 id token 换取真实 OpenAI key，`subscription` 保留 token 并路由到 ChatGPT 后端。凭据解析（含刷新与账号请求头）集中在 [`llm_credentials.py`](../packages/core/src/divine_core/llm_credentials.py)，所有 `get_provider` 调用点现在都经它而非自己读行。**该关注点已从 Codex 自身源码确认**（`codex-rs/core/src/client.rs` 向 `/responses` 发请求），因此 `chatgpt` 不再经 LiteLLM 路由：[`chatgpt_responses.py`](../packages/agent/src/divine_agent/providers/chatgpt_responses.py) 直接使用 Responses API。端到端仍未验证 —— 需要 ChatGPT Plus 账号 —— 且 UI 现在带有明确的风险提示，而不只是「实验性」一词。
- [x] **M3-3** 层级解析器：`LLMConfig` 变更 → `WorkspaceCapability` 刷新 → `GET /capabilities` 变更层级 —— `LLMConfigService._refresh_capability` 重算功能与自主度（保留 `routing_overrides`），尽力发出 `capability.changed` WS 事件；`/capabilities` 已通过 `build_workspace_overlay` 叠加生效的 `LLMConfig`
- [x] **M3-4** 4 种智能体模式的 LangGraph 状态机：`generation`、`execution`、`diagnosis`、`conversation` —— [`graphs/`](../packages/agent/src/divine_agent/graphs/)（`langgraph` 惰性导入）；各自 `build_*_graph(provider)`；测试在 [`test_graphs.py`](../packages/agent/tests/test_graphs.py) 中经 MockProvider 覆盖
- [x] **M3-5** 版本化提示词 + 执行可复现：按 `AgentSession` 持久化 `prompt_version_id`、`model_id`、`seed`、`temperature` —— [`prompts/loader.py`](../packages/agent/src/divine_agent/prompts/loader.py)（`prompt_id` `v1/name@sha256:…`、`PromptDriftError`）+ `v1/*.md`；仓库层 [`prompt_versions.py`](../packages/db/src/divine_db/repositories/prompt_versions.py)（`get_hash`/`ensure`）+ [`agent_sessions.py`](../packages/db/src/divine_db/repositories/agent_sessions.py)（`AgentSession` 上的可复现字段）

#### LLM 驱动的生成器

- [x] **M3-6** PRD 自然语言生成 —— 智能体抽取用户故事 → 起草用例 + 边界变体（`POST /generators/prd` SSE；[`generators/prd.py`](../packages/agent/src/divine_agent/generators/prd.py) 的 `PrdGenerator` 驱动 GENERATION 图；`GeneratorService.run_prd` 持久化 `AgentSession` 复现信息+成本 + DRAFT 用例；CLOUD/LOCAL 经生效 `LLMConfig` 门禁 → 409；智能体步骤 `code=""` 在执行期由 M3-10 翻译）
- [x] **M3-7** URL 语义生成 —— LLM 把自然语言意图（「结算流程」）分解为某 URL 上的 FE_WEB 旅程用例（`POST /generators/url-semantic` SSE；[`generators/url_semantic.py`](../packages/agent/src/divine_agent/generators/url_semantic.py)；智能体步骤驱动 `playwright-mcp`，执行期由 M3-10 翻译；`GeneratorService.run_url_semantic` 持久化 `AgentSession` + DRAFT 用例；CLOUD/LOCAL 经生效 `LLMConfig` 门禁 → 409）。自主式 browser-use 探索（实时导航）是 v1.x 的后续项；此处交付的是意图感知的生成切片。
- [x] **M3-8** OpenAPI 增强 —— 确定性核心 + AI 边界用例（边界、模糊、负例）（`POST /generators/openapi` 的 `include_llm_edge_cases` 选项；[`generators/openapi_enrich.py`](../packages/agent/src/divine_agent/generators/openapi_enrich.py) 的 `OpenApiEnricher` 基于 `op_summaries()`；`_enrich_openapi` 持久化边界用例 + `AgentSession`；ZERO-safe —— 无 LLM → `llm_enrich_skipped` 帧，确定性核心不受影响）
- [x] **M3-9** MCP 工具发现生成 —— 连接自定义 MCP，LLM 探索其工具，提出用例（`POST /generators/mcp-discovery` SSE；[`generators/mcp_discovery.py`](../packages/agent/src/divine_agent/generators/mcp_discovery.py) 基于服务商已持久化的 `config_json.tools` 目录；`GeneratorService.run_mcp_discovery` 持久化 `AgentSession` + 路由到该服务商的 DRAFT 用例；空目录 → `EMPTY_CATALOG` 错误帧；CLOUD/LOCAL 经生效 `LLMConfig` 门禁 → 409）

#### 运行时 + 诊断

- [x] **M3-10** 动作→代码的运行时翻译：只有 `action` 的步骤在执行时被翻译为 MCP 调用（[`graphs/execution.py`](../packages/agent/src/divine_agent/graphs/execution.py) 的 `translate_single_step`；执行器 `run_test_case` 绑定工作区 LLM → `StepTranslator`，传入 `execute_step`；LOCAL/CLOUD 下无代码步骤 → 翻译→调用，不可翻译 → `AGENTIC_TRANSLATE_FAILED` SKIP，ZERO/无 LLM 行为不变仍为 SKIP）
- [x] **M3-11** 失败时的 AI 诊断（取代 `MANUAL_TRIAGE` → `REGRESSION` / `FLAKE` / `INFRA` / `SPEC_DRIFT` / `MANUAL_TRIAGE` + 置信度）（权威定义：DATA_MODEL.md §3.x DiagnosisKind 枚举）—— LLM 生效时 `DefectAutoFiler.diagnoser` 运行 [`graphs/diagnosis.py`](../packages/agent/src/divine_agent/graphs/diagnosis.py)，写入 `agent_diagnosis_kind` + `agent_confidence` + `agent_diagnosis` 根因；`build_llm_diagnoser()` 自身以生效 `LLMConfig` 为门禁（ZERO/无 LLM → 正则分桶不变）；执行器 `deps.build_defect_auto_filer(enable_llm_diagnosis=True)`
- [x] **M3-12** AI 面板对话（对话模式）—— `POST /agent/chat` [`routers/agent_chat.py`](../apps/api/src/divine_api/routers/agent_chat.py) + [`services/agent_chat_service.py`](../apps/api/src/divine_api/services/agent_chat_service.py) 持久化 `AgentSession`（CONVERSATION）+ 消息；前端 [`AiPanel.tsx`](../apps/web/src/components/shell/AiPanel.tsx) 经 [`chat-client.ts`](../apps/web/src/lib/chat-client.ts) 提供实时流式输入框/对话线程。**注意：** 采用原生实现（fetch+ReadableStream SSE）而非 `assistant-ui`/`@ai-sdk/react`，以便面板在无新运行时依赖的情况下可构建/可测试；切换到 assistant-ui 是非破坏性的后续项（端点相同）。
- [x] **M3-13** 流式：token 输出用 SSE + 工具调用事件用 WebSocket —— `/agent/chat` 流式输出 `progress`/`token`/`done` SSE 帧（`provider.stream_complete`）；模型的工具请求发出一个 `tool` SSE 帧，并在 `workspace:<id>` WS 频道镜像 `agent.tool.call`（前端 `WorkspaceEvent` 联合类型 + 确认卡片；变更操作始终按 AUTONOMY.md §3 门禁）

#### 成本 + 自主度

- [x] **M3-14** 按会话与按工作区的成本追踪，经 LiteLLM 成本计算 + 预算守卫（软告警）（每次 LLM 运行都会写入 `AgentSession.cost_usd`/tokens；`GET /workspaces/:id/cost` [`services/cost_service.py`](../apps/api/src/divine_api/services/cost_service.py) 按服务商+类型汇总 + 软日预算 `over_budget`/`alert`，来自 `LLMConfig.config_json.daily_cap_usd` 默认 $50 —— 仅建议，绝不阻塞（硬停 = M7）；前端 [`CostPanel.tsx`](../apps/web/src/components/settings/CostPanel.tsx) 位于 设置 → LLM）
- [x] **M3-15** 自主度级别（`manual` / `assist` / `semi_auto` / `auto`）+ 设置 → 自动化页面（`GET/PUT /workspaces/:id/autonomy` [`routers/autonomy.py`](../apps/api/src/divine_api/routers/autonomy.py) + [`services/autonomy_service.py`](../apps/api/src/divine_api/services/autonomy_service.py)；级别存于 `WorkspaceCapability.autonomy_level`；ZERO→manual 门禁 `400 AUTONOMY_REQUIRES_LLM`；审计 `autonomy.update`；前端 [`AutomationPanel.tsx`](../apps/web/src/components/settings/AutomationPanel.tsx) 的单选卡片位于 设置 → 自动化）
- [x] **M3-16** 逐功能自主度覆盖（`generation`、`execution`、`diagnosis`、`defect_file`）（[`core/autonomy.py`](../packages/core/src/divine_core/autonomy.py) 的 `KNOWN_OVERRIDE_KEYS` + 各层级默认 + `compute_effective`；覆盖持久化在 `features_json.autonomy_overrides`；未知键 `400 UNKNOWN_OVERRIDE_KEY`；前端高级覆盖开关 + 服务端计算的 `effective` 映射）

### 完成定义

CLOUD 层级在 ≥ 5 个服务商上验证通过：anthropic、openai、gemini、groq、openrouter。自主度 `assist` 可用（AI 提议 → 人工批准）。成本透明度在 UI 中可见。

---

## M4 — LOCAL 层级打磨 + 发布就绪（3 周）

**目标：** 生产级。本地 LLM。SDK + CLI。评测框架。公开 OSS 发布。

### 验收标准

#### LOCAL 层级

- [~] **M4-1** LOCAL 层级已在以下环境验证：Ollama、llamacpp server、vLLM、LM Studio（代码完成 —— 四个服务商的 provider→model 映射 + `base_url` 强制 + `LOCAL_TIER_DEFAULTS` + `requires_base_url()` 在 [`litellm_router.py`](../packages/agent/src/divine_agent/providers/litellm_router.py)，测试全绿；**实时冒烟现已可复现**：经 [`scripts/local-tier-smoke.sh`](../scripts/local-tier-smoke.sh) + [`validate_local_tier.py`](../scripts/validate_local_tier.py) —— docker-compose 的 `local-smoke` profile 启动仅 CPU 的 Ollama 并拉取 `qwen2.5:0.5b`，`make local-smoke` 执行一次真实补全，并作为 [`m4-local-tier.yml`](../.github/workflows/m4-local-tier.yml) 接入 CI。首次绿跑后翻为 `[x]`；需要一个 Docker daemon）
- [x] **M4-2** `fastembed` 本地 embedding（BAAI/bge-small，384d）→ 在 ZERO+fastembed 组合下语义检索可用（已交付 —— [`core/embeddings.py`](../packages/core/src/divine_core/embeddings.py) 的 `Embedder` + 惰性 `FastEmbedEmbedder` + `MockEmbedder`；[`services/semantic_search_service.py`](../apps/api/src/divine_api/services/semantic_search_service.py) 余弦排序，带回退到词法匹配；`GET /test-cases/search`；`DIVINE_EMBEDDINGS=fastembed`，`core[embeddings]` extra）

#### 部署

- [x] **M4-3** Helm chart 生产级：HPA、就绪/存活探针、NetworkPolicy、PodDisruptionBudget（已交付 —— templates/{hpa,pdb,networkpolicy,runner-deployment}.yaml + values；api/web 探针已具备；`helm lint` 全绿）
- [~] **M4-4** 离线隔离部署已验证 —— 在无出站网络的 k8s 上可运行（所有镜像预加载、Ollama 在集群内）（代码完成 —— 集群内 Ollama 模板 + `values-airgapped.yaml`（拒绝出站的 NetworkPolicy + 集群内 baseUrl）+ `scripts/airgapped-bundle.sh` 镜像/chart 打包器；两套 value 均 `helm lint` 全绿。**出口封闭现已纳入 CI 门禁**：经 [`check_airgapped_policy.py`](../scripts/check_airgapped_policy.py)（默认拒绝 + 无公网出站 + 集群内 Ollama，在每个 PR 上断言并带负向对照）+ [`airgapped-kind-validate.sh`](../scripts/airgapped-kind-validate.sh) 在 kind+Calico 上实跑（手动 [`m4-airgapped.yml`](../.github/workflows/m4-airgapped.yml)）；kind 绿跑后翻为 `[x]`，完整应用栈的离线隔离仍需要真实集群，即 —— 需要一个离线隔离的 k8s）
- [~] **M4-5** `divine-py` SDK 发布到 PyPI（由 OpenAPI 生成）（代码完成 —— [`sdk/python`](../sdk/python) 的带类型 httpx 客户端跟随 OpenAPI schema + Apache-2 + `release-python-sdk.yml` 的 Trusted-Publishing 工作流现在每个 PR 都跑一次 `twine check` 发布空跑（证明 wheel + sdist 元数据可被接受）；**PyPI 发布待办** —— 需要配置 project + OIDC publisher）
- [~] **M4-6** `@kline/divine-sdk` TS SDK 发布到 npm（代码完成 —— [`sdk/typescript`](../sdk/typescript) 无依赖 fetch 客户端，严格 tsc 全绿 + `release-ts-sdk.yml` 每个 PR 跑 `npm pack` + `npm publish --dry-run`；tag 发布与手动恢复使用经 `release` 环境的 npm OIDC Trusted Publishing，无需长期 npm token；**首次 npm 发布待办**）
- [x] **M4-7** `divine` CLI：`divine run`、`divine cases list`、`divine mcp ls`（已交付 —— [`cli`](../cli) 是基于 kline-divine-sdk 的 argparse 前端；run/cases-list/mcp-ls 打到真实 API，连接由环境变量驱动，出错或执行失败时非零退出）

#### 评测 + 可观测性

- [x] **M4-8** 评测框架后端（`POST /eval/runs`、`GET /eval/runs/:id`）+ 黄金固定数据：20 个 PRD、10 份 OpenAPI 规格、15 次失败执行
- [x] **M4-8a** **评测固定数据许可证审计。**（已交付 —— 45 份合成 CC0 固定数据 + 每个测试集的 index.json + eval/fixtures/LICENSES.md）审计所有评测固定数据（20 个 PRD、10 份 OpenAPI 规格、15 次失败执行）的许可证兼容性。要求：CC0 / Apache-2 / MIT / 公有领域。不得含专有或抓取内容。在 `eval/fixtures/LICENSES.md` 中逐条记录许可证。拒绝不兼容的固定数据并以合成等价物替换。规范：[AI_AGENT.md §15 eval suite](./AI_AGENT.md#15-testing-the-agent)。
- [x] **M4-9** 按工作区、按服务商、按生成类型的成本仪表盘（已交付 —— 后端按服务商 + 按类型的汇总已在 [`cost_service.py`](../apps/api/src/divine_api/services/cost_service.py)（M3-14）；前端 [`CostPanel.tsx`](../apps/web/src/components/settings/CostPanel.tsx) 现在同时渲染服务商与生成类型的细分表格）
- [x] **M4-10** 时间旅行式执行回放 UI（只读单步，带截图 + LLM 消息）（已交付 —— runs_.$runId.replay.tsx 时间轴滑块 + 上一步/下一步 + 键盘单步、逐步截图 + 结果/错误、执行日志与 LLM 消息面板；从执行详情链接进入）
- [x] **M4-11** 可观测性：OpenTelemetry trace 接线、Prometheus `/metrics`、可选 Langfuse compose 服务（已交付 —— OTel + `/metrics` 已在 [`observability.py`](../apps/api/src/divine_api/observability.py)（api）+ runner 中接线；随包的 Langfuse compose 服务后来被移除 —— 请用自己的 compose 文件运行 Langfuse，见 docs/DEPLOYMENT.md）

#### 打磨

- [x] **M4-12** i18n: 简体中文 + English（已交付 —— i18next 的 ZH+EN 词典 + 按浏览器语言初始化 + `setLocale()` + 顶栏 [`LanguageSwitcher.tsx`](../apps/web/src/components/shell/LanguageSwitcher.tsx)）
- [x] **M4-13** a11y 审计通过（axe DevTools 无严重违规）（已交付 —— [`axe.test.tsx`](../apps/web/src/components/shared/axe.test.tsx) 扩展了 M4 交互面审计，经 vitest-axe 断言零严重违规；共享组件的基线审计全绿）
- [x] **M4-14** 文档站（Astro Starlight），含入门 + API 参考 + 教程（已交付 —— [`docs-site/`](../docs-site) 的 Starlight 脚手架：简介、入门、教程、能力层级、API 参考（实时 /openapi.json）、CLI）
- [x] **M4-15** `examples/` 中的示例项目（已交付为四个 stub 目录，后合并为单一可运行的 [`examples/demo-app`](../examples/demo-app)）
- [x] **M4-16** Dogfood：Divine 在 CI 中测试 Divine（主流水线上的冒烟测试集全绿）（已交付 —— [`dogfood.yml`](../.github/workflows/dogfood.yml) 启动 compose 栈并对运行中的 API 执行 [`tests/dogfood/smoke.sh`](../tests/dogfood/smoke.sh)：health、能力层级、OpenAPI schema、/metrics）

#### 工作区可移植性 + 运维加固

- [x] **M4-29** **工作区导出。**（已交付 —— [`jobs/export_workspace.py`](../apps/runner/src/divine_runner/jobs/export_workspace.py) 汇总所有实体 → gz tar → 归档桶 → 24h 预签名 URL；密钥 `*_encrypted` 已 REDACTED；`POST /workspaces/:id/export` + `GET …/export/:job_id` OWNER/ADMIN）`POST /workspaces/:id/export` 返回签名 URL 以下载 `workspace-<id>-<timestamp>.tar.gz`，内含：所有实体的 JSON（工作区元数据 + 项目 + 测试集 + 用例 + 步骤 + 执行元数据 + 缺陷 + 需求 + 集成 [密钥**已 REDACTED**]）、产物清单（MinIO key 列表 + 24h 有效的签名 URL）、提示词（版本化）、LLM 配置（已 REDACTED）、最近 N 天的审计日志。后台 ARQ 任务组装归档，上传到 MinIO，TTL 7d。用例：合规审计、自托管迁移、备份。交叉引用：[API.md §3.1 workspaces](./API.md#31-auth--workspace)、[DATA_MODEL.md §11 seed](./DATA_MODEL.md#11-seed-data)。
- [x] **M4-30** **工作区导入。**（已交付 —— [`services/workspace_import_service.py`](../apps/api/src/divine_api/services/workspace_import_service.py) 解析 tar → 校验 schema_version → 新工作区、重映射外键、按 public_id 去重；密钥需手工重新录入；`POST /workspaces/import` 多部分上传）`POST /workspaces/import` 以 multipart 上传导出归档。校验 schema 版本兼容性，按 `public_id` 去重，创建新工作区。密钥**必须**手工重新录入（不属于导入内容）。用例：从导出恢复、为预发环境克隆。
- [x] **M4-31** **外部 webhook 重试队列。**（已交付 —— [`services/webhook_retry_queue.py`](../apps/api/src/divine_api/services/webhook_retry_queue.py) 入队+去重，[`jobs/dispatch_webhook.py`](../apps/runner/src/divine_runner/jobs/dispatch_webhook.py) 退避+死信，迁移 `0029`）所有外部 API 调用（Jira / Linear / GitHub / Slack / GitLab）都经 `WebhookRetryQueue`（ARQ 任务，指数退避：1s、5s、30s、5m、1h、6h、24h，最多 7 次尝试）。DB 表 `webhook_dispatch_attempts(id, integration_id, payload_hash, attempt_n, status, error, created_at, next_retry_at)` —— schema 在 M4 迁移中添加。死信：7 次失败后，把集成标记 `status=error` 并在 UI 中暴露。幂等：调用方必须提供幂等键；队列负责去重。用例：Jira/Slack 的 5xx 很常见，避免数据丢失。交叉引用：[DATA_MODEL.md §3.8 integrations](./DATA_MODEL.md#38-integrations-kind-enum-expanded)。
- [x] **M4-32** **审计日志轮转 + 归档。**（已交付 —— [`jobs/rotate_audit_logs.py`](../apps/runner/src/divine_runner/jobs/rotate_audit_logs.py) 每日 cron，按工作区/月把 gz JSONL 写入归档桶，`POST /audit/restore` 入队重新导入）Schema 已存在（M1a 起的 `audit_logs` 表）。ARQ 定时任务（每日）：超过 `DIVINE_AUDIT_LOG_RETENTION_DAYS`（默认 `365`）的行迁移到 MinIO 冷存储，按工作区按月压缩为 JSONL（`s3://divine-archive/audit/<workspace_id>/<YYYY-MM>.jsonl.gz`）。热库表只保留最近 365 天。可选恢复端点 `POST /audit/restore?from=<YYYY-MM>&workspace_id=<id>` 把归档的月份重新导入以便查询。用例：合规留存 + 防止库膨胀。交叉引用：[DATA_MODEL.md §3.11 audit log](./DATA_MODEL.md#311-audit-log)、[DATA_MODEL.md §9 soft-delete & retention](./DATA_MODEL.md#9-soft-delete--retention)。
- [ ] **M4-33** **经 Streamable HTTP 的远程 MCP 访问。**（在 #143 交付）Divine 自己的 MCP 服务器（`@kline/divine-mcp`、`packages/mcp-npx`）只支持 stdio —— 客户端必须与被测项目跑在同一台机器上。交付 `mcp-relay/`：一个 [mcp-proxy](https://github.com/sparfenyuk/mcp-proxy) 容器，把同一个 stdio 服务器以 Streamable HTTP 传输方式暴露在 `/mcp`，使远程 MCP 客户端（智能体运行时、其他主机上的 IDE）能经 TLS 驱动自托管的 Divine。中继子进程从 compose 继承 `DIVINE_API_URL`/`DIVINE_API_KEY`；客户端用 `X-API-Key: $MCP_RELAY_TOKEN` 对中继本身认证，独立于 Divine API key。作为部署栈的一部分交付（`compose.deploy.yml`）+ 记录于 [DEPLOYMENT.md §1.5](./DEPLOYMENT.md#15-reverse-proxy-tls)。Compose 无法在没有 override 的情况下从 `infra/docker/docker-compose.yml` 提供此服务，因为 Compose 合并 `ports` 列表的方式是追加 —— 因此需要独立的部署文件。

#### 发布就绪

- [x] **M4-17** OSS 发布文件：`LICENSE`（**Apache 2.0**）、`CONTRIBUTING.md`、`CODE_OF_CONDUCT.md`、`SECURITY.md`、`.github/ISSUE_TEMPLATE/*`、`.github/PULL_REQUEST_TEMPLATE.md`

### 完成定义

打 tag `v1.0.0`。在 HN / Reddit / dev.to 宣布。Discord + 社区论坛就绪。前 10 个社区安装确认成功。

---

# v1.x —— Tier B（发布后）

## M5 — 时间旅行与评测 UI（3 周）

- [x] **M5-1** 完整的时间旅行回放 UI，带 diff 查看器（每步的状态增量）
- [x] **M5-2** 评测套件 UI：定义黄金数据集、每周 CI 运行、评分回归仪表盘
- [x] **M5-3** 按工作区的版本化提示词分叉（基于文件默认值之上的 DB 覆盖层）
- [x] **M5-4** 提示词 A/B 测试框架

## M6 — 差异感知的测试选择（3 周）

- [x] **M6-1** Git diff 解析器 → 经 LLM 的影响分析 → 为 PR 只运行相关用例
- [x] **M6-2** 大型测试集的 CI 提速 10 倍（已基准测试）
- [x] **M6-3** 需要 CLOUD 层级（LLM 驱动）；在 ZERO 层级回退为全量执行

## M7 — 成本仪表盘 + 完整预算守卫（2 周）

- [x] **M7-1** 按用户强制消费上限
- [x] **M7-2** 自动降级模型规则（例如 > $10/次执行 → 切换到更便宜的模型）
- [x] **M7-3** 超预算硬停（阻断新的 LLM 调用）
- [x] **M7-4** 经 Slack / 邮件的支出告警

## M8 — 自定义智能体定义（4 周）

- [x] **M8-1** YAML / Python 插件：定义智能体角色、提示词、工具白名单、模型偏好
- [x] **M8-2** 示例：用于渗透测试流程的 `SecurityAgent`；用于无障碍检查的 `A11yAgent`
- [x] **M8-3** 插件 SDK `divine.plugins`（Python entrypoint 发现）

## M9 — 插件 SDK（3 周）

- [x] **M9-1** 经 Python entrypoint 的自定义 MCP
- [x] **M9-2** 自定义报告插件（例如 XRay、qTest）
- [x] **M9-3** 自定义集成适配器（例如 Asana、ClickUp）
- [x] **M9-4** 市场概念页（列出社区插件）

---

# v2.x —— Tier C

## M10 — 测试智能（黑盒/灰盒/白盒 + QA 思维）

- [x] **M10-1** 一等公民的 `BLACK_BOX`、`GRAY_BOX`、`WHITE_BOX` 元数据，独立于测试层级；测试集默认 + 用例覆盖 + 生效回退。
- [x] **M10-2** ZERO 层级下的确定性风险驱动策略，带版本化的 草稿/编辑/批准；可选的 LOCAL/CLOUD 增强经 `packages/agent`。
- [x] **M10-3** QA 思维检查覆盖假设、失效模式、风险优先级、可观测判定依据、负例/边界/权限/状态/并发/恢复/无障碍维度、排除项与剩余风险。
- [x] **M10-4** `divine.whitebox.v1` 本地服务商契约，带 pytest 与 Vitest/Jest 适配器、原生测试源码、仓库自有的覆盖率门禁与归一化覆盖率。
- [x] **M10-5** 既有 `divine-output` 与 `PublishSession` 流程承载方法、层级、框架、策略、原生源码、结果与覆盖率，不引入并行的目录或发布路径。
- [x] **M10-6** Web 用例支持方法徽标/筛选/覆盖与策略的审阅/编辑/批准；执行详情展示白盒覆盖率。

## M11 — 自愈测试（5 周）

- [x] **M11-1** 选择器变更检测
- [x] **M11-2** AI 修复 → 提议更新后的步骤
- [x] **M11-3** 保存更新后的步骤（受自主度门禁）
- [x] **M11-4** 完全自愈需要 `auto` 自主度级别

## M12 — 带 AI 解释的视觉回归（4 周）

- [x] **M12-1** 截图对比（像素 + 感知）—— 像素对比已交付；`components/runs/ScreenshotDiffViewer.tsx` + 纯函数 `screenshot-diff.ts` 计算，执行详情用例证据面板中的「Diff」标签页（并排 / 叠加 / 红色叠加视图，`% pixel diff` 徽标）。感知模式作为禁用 stub 脚手架（随 M12-2 的视觉 LLM 落地）。无后端改动 —— 经既有的预签名 URL API 比较一次执行中的任意两个 SCREENSHOT 产物。基线持久化 + 按用例阈值调优推迟到 M12-3。
- [ ] **M12-2** 经视觉 LLM 的语义解释（「按钮颜色从绿色变成蓝色」）
- [x] **M12-3** 按用例的阈值调优（已交付 —— `TestCase.diff_threshold` 列 [迁移 `0050_case_diff_threshold`] + [`schemas/test_case.py`](../apps/api/src/divine_api/schemas/test_case.py) 中的 `TestCaseUpdate.diffThreshold` [0-255]；前端 [`ScreenshotDiffViewer.tsx`](../apps/web/src/components/runs/ScreenshotDiffViewer.tsx) 的 `ThresholdControl` 经 `PATCH /test-cases/:id` 加载/持久化覆盖值，未设置时回退到 `DEFAULT_PIXEL_THRESHOLD`）

## M13 — 移动端测试（5 周）

- [ ] **M13-1** `appium-mcp` 完整包
- [ ] **M13-2** 移动端生成器策略（iOS/Android）
- [ ] **M13-3** 设备农场集成（BrowserStack 适配器）

## M14 — 桌面测试（5 周）

- [ ] **M14-1** `computer-use-mcp` 集成（`FE_DESKTOP` 的屏幕级默认）—— **仅配置**：`builtin_specs.py` 注册了该服务商且路由默认指向它，但本仓库不存在 `computer-use-mcp` 的二进制或模块，因此落到该默认值的步骤会在 spawn 阶段失败
- [ ] **M14-2** 通用桌面 UI 测试（Electron、Win32、macOS）—— `electron-mcp`（CDP/DOM）+ `computer-use-mcp` 兜底 —— **仅配置**，与 M14-1 相同
- [x] **M14-3** 经无障碍树的 Slint 桌面测试 —— `slint-mcp`（无头软件渲染器）；见 [DESKTOP_TESTING.md](./DESKTOP_TESTING.md) 与 `examples/slint-demo/`
- [x] **M14-4** 经 W3C WebDriver 的 Tauri 2 桌面测试 —— `tauri-mcp`，以进程内方式随包提供、对接应用内嵌服务器；在 `tauri-driver` 不存在的 macOS 上同样可用

## M15 — 多智能体集群（6 周）

- [ ] **M15-1** LangGraph 编排：Planner + Executor + Critic
- [ ] **M15-2** 更高质量的复杂测试编排（多步端到端）
- [ ] **M15-3** 智能体间消息总线

## M16 — PR 代码补丁（5 周）

- [ ] **M16-1** 诊断 `REGRESSION` → AI 编写修复 → 开 PR
- [ ] **M16-2** 需要 `auto` 自主度 + GitHub 集成的写权限范围
- [ ] **M16-3** 强审计 + 评审门禁（默认不自动合并）

---

# 待办（v2 之后）

- 性能 / 负载测试集成（k6 适配器）
- 合规包（SOC 2 控制项、ISO 27001 辅助）
- 多数据库（MySQL / SQLite / Mongo），视社区需求
- 由社区派生的托管 SaaS
- MCP 插件 / 提示词 / 智能体市场
- 联邦式多工作区分析
- 跨工作区测试用例共享

---

# 横切说明

- **每个里程碑都有验收标准 + 完成定义**
- **每个 PR 引用一条验收标准**（`Closes #M2-3`）
- **每个里程碑之后都做 dogfood** —— Divine 在 CI 中测试 Divine
- **公开路线图通过 GitHub Projects 保持同步**
- **层级门禁先在 ZERO 层级测试** —— 新功能必须先能在 ZERO 层级工作，再加 LLM 增强
- **向后兼容**：从 M1 起，破坏性 schema 变更需要迁移 + 在 CHANGELOG 中的弃用说明

---

## 给 vibe coder 的提示

- **ZERO 层级优先。** 功能先确定性地跑通，再写 LLM 调用。
- **完成一个里程碑再往下走。** 不要并行推进 M2 与 M3。
- **每次实现 UI 都对照 `UI_SPEC.md`。**
- **契约变更时更新其他文档**（[API.md](./API.md)、[DATA_MODEL.md](./DATA_MODEL.md)、提示词）。
- **每个里程碑之后自己冒烟测试产品。** 如果 Divine 无法测试 Divine，我们就辜负了这个愿景。
- **卡住超过 2 小时？** 在 PR 描述里写出问题，而不是靠猜。
- **能力门禁对 LLM 功能是强制的** —— 阅读 [CAPABILITY_TIERS.md](./CAPABILITY_TIERS.md)。
