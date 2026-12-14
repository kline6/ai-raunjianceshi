# docs/UI_SPEC.md

> 前端组件规格。实现新界面时，把本文档当作权威检查清单。（最初派生自已删除的发布版 HTML 原型；现在本文档是唯一的视觉事实来源。）

> **当前就绪状态契约：** UI 没有模型服务商分层。手动 TCM
> 在没有 LLM 的情况下仍然可用；可执行控件与 AI 控件依赖
> `llm.status=ready`。下文出现的旧分层标签只描述历史原型。

> ℹ️ **目前已建成：** 全部 M1b 只读界面 + M1d 写入流程、确定性生成，以及 M10 测试智能相关界面。AI 面板在 ZERO 下通过 `<Gated>` 隐藏。见 [ROADMAP.md](./ROADMAP.md)。

---

## 1. 基础

### 1.1 技术选型
- **Vite 6 + React 19 + TS + TanStack Router**（SPA，对自托管友好 —— 不再是 Next.js）
- **TanStack Query** 管理服务端状态，**Zustand** 管理全局 UI 状态（侧边栏、AI 面板、capabilities、tier）
- **`@ai-sdk/react` + `assistant-ui`** 用于 AI 流式对话（thread、工具渲染、与服务商无关）
- **Monaco Editor** 用于编辑 `step.code`（TS/Python），**dnd-kit** 用于步骤重排
- **Recharts** 负责图表，仪表盘组件可选 **Tremor** 基础组件
- Tailwind 4 + 自定义配置（token 见 1.3 节）
- shadcn/ui 提供基础组件
- Lucide React 提供图标
- Geist + Geist Mono（通过 `@fontsource/geist` 自托管 —— 不依赖 Google Fonts CDN）
- 构建产物：`dist/` 静态文件，Docker / Helm 中由 nginx 提供；后端 FastAPI 经反向代理 `/api/*` + `/ws`

参见：[DEPLOYMENT.md](../DEPLOYMENT.md)、[ARCHITECTURE.md](../ARCHITECTURE.md)。

### 1.2 应用布局
所有已认证路由共用常驻外壳：

```
┌──────────┬─────────────────────────────────────┬──────────────┐
│          │  Topbar (crumbs · search · actions) │              │
│ Sidebar  ├─────────────────────────────────────┤   AI Panel   │
│  224px   │                                     │    380px     │
│          │           Main content              │              │
│          │                                     │              │
└──────────┴─────────────────────────────────────┴──────────────┘
       1440px design width, 900px design height
```

布局网格：根元素 `.app` 上使用 `grid-template-columns: 224px 1fr 380px`。

响应式：宽度低于 1280px 时，AI 面板变为可折叠浮层（状态由 Zustand store `useAiPanel` 管理）。侧边栏保持固定。

### 1.3 设计 token

定义在 `apps/web/src/styles/globals.css`：

```css
:root {
  --bg-base: #0a0a0a;
  --bg-elev-1: #111111;
  --bg-elev-2: #161616;
  --bg-elev-3: #1c1c1c;
  --bg-hover: #1f1f1f;

  --border-subtle: #1c1c1c;
  --border: #262626;
  --border-strong: #333;

  --fg-1: #fafafa;   /* primary text */
  --fg-3: #a3a3a3;   /* secondary */
  --fg-4: #737373;   /* muted */
  --fg-5: #525252;   /* placeholder */

  --accent: #4ade80;          /* primary action, pass */
  --accent-fg: #052e16;       /* text on accent */
  --accent-dim: rgba(74,222,128,.12);

  --red: #f87171;             /* fail */
  --amber: #fbbf24;           /* warn, flaky */
  --blue: #60a5fa;            /* info, running */
  --violet: #a78bfa;          /* AI-generated */

  --radius: 6px;
  --radius-lg: 8px;
}
```

等价的 Tailwind 类（若使用 shadcn）：`bg-background`、`text-foreground`、`border-border`、`text-muted-foreground` 等 —— 通过 `tailwind.config.ts` 映射。

### 1.4 字体层级

| 用途 | Class | 说明 |
|----------|-------|--------|
| 页面标题 | `text-[18px] font-semibold tracking-[-.01em]` | "Dashboard"、"Test Cases" |
| 卡片标题 | `text-[13px] font-semibold` | `Card` 内部的标题 |
| 正文 | `text-[13px]` | 默认 —— 注意：**不是** 14px |
| 小号 | `text-[12.5px]` | 元数据、表格单元格 |
| 极小 | `text-[11px] text-muted-foreground` | 时间戳、eyebrow 标签 |
| Eyebrow | `text-[11px] uppercase tracking-[0.07em] text-[var(--fg-5)] font-medium` | 分区标签 |
| 代码/ID | `font-mono text-[11.5px]` | 所有 ID、代码、路径使用等宽字体 |

---

### 1.5 能力门禁渲染

Divine 按 3 种状态运行（ZERO / LOCAL / CLOUD —— 见 [CAPABILITY_TIERS.md](../CAPABILITY_TIERS.md)）。UI **不得**假设 AI 可用。每个 AI 能力入口都要经过能力门禁。

**应用启动：**
```ts
// src/lib/capabilities.ts
const res = await fetch('/api/v1/capabilities'); // no auth required
useCapabilities.setState({ tier, provider, model, features, autonomy });
```

**包装组件：**
```tsx
<Gated feature="ai_generation">
  <GenerateButton />
</Gated>

// with a fallback placeholder:
<Gated feature="ai_generation" fallback={<DisabledPlaceholder reason="LLM not configured" />}>
  <GenerateButton />
</Gated>
```

**用于内联条件判断的 Hook：**
```tsx
const canDiagnose = useFeatureEnabled('ai_diagnosis');
return canDiagnose ? <AgentDiagnosisCard /> : <ManualTriageCard />;
```

**能力变更：** 订阅 WS 事件 `capability.changed`（管理员更新 LLM 配置时广播）→ 重新拉取 `/capabilities` → 触发所有 `<Gated>` 使用方重渲染（Zustand 订阅）。

**特性键（权威清单 —— 与 [CAPABILITY_TIERS.md § 10](../CAPABILITY_TIERS.md#10-capability-endpoint-contract) 中 `/capabilities` 响应保持一致）：**

- `ai_generation` —— PRD / URL 语义 / MCP 发现式生成
- `ai_diagnosis` —— 失败执行的根本原因叙述
- `ai_translation` —— 运行时动作→代码转换 + 每步骤的 "Translate to code"
- `ai_chat` —— 智能体对话输入器（文本流、工具调用）
- `ai_panel` —— AiPanel 界面是否渲染（ZERO 下为 false → 外壳重排为两列网格；见 § 2.3）
- `embeddings_semantic` —— 基于 embeddings 的语义搜索（独立开关；若选择启用 `fastembed`，在 ZERO 下也可为 true）
- `fts_search` —— FTS 回退搜索（恒为 true）
- `autonomy_assist`、`autonomy_semi_auto`、`autonomy_auto` —— 在 Settings → Automation 中呈现的自主级别
- `auto_defect_filing_ai` —— AI 推理式自动登记（仅 CLOUD/LOCAL）
- `auto_defect_filing_rule` —— 规则式自动登记（恒为 true；ZERO 下可用）

确定性能力（手动 TCM、OpenAPI 生成器、Recorder、Crawler、MCP 执行器）**不**受门禁限制 —— 始终启用。

### 1.6 分层徽标（topbar）

Topbar 右上角的小徽章，紧邻搜索面板触发器之前：

| 分层 | 外观 | 颜色 token |
|------|----------|-------------|
| ZERO | `ZERO` | 灰 `bg-elev-2 text-fg-3` |
| LOCAL | `LOCAL · ollama:llama3.1` | 蓝 `bg-blue/10 text-blue border-blue/20` |
| CLOUD | `CLOUD · anthropic:claude-sonnet-4-5` | 紫 `bg-violet/10 text-violet border-violet/20` |

点击 → 弹出 Popover（shadcn），包含：
- 分层名 + 服务商 + 模型
- 延迟（最近一次 `/llm-config/test` 结果，等宽字体）
- 最近 24h token 消耗（若有成本统计）
- "Configure" 链接 → `/settings/llm`
- "Switch autonomy" 链接 → `/settings/automation`

组件：`<TierBadge />`（见 4.10 节）。

### 1.7 横幅（系统级消息）

横幅区域位于 Topbar 之下、主内容之上。同一时间最多显示 1 条，其余排队。

| 横幅 | 触发条件 | 基调 | 行为 |
|--------|---------|------|----------|
| ZERO 手动模式 | tier=ZERO，且从未被关闭（按用户持久化在 localStorage） | 信息灰 | "Running in manual mode. AI features off. [Enable AI →]" —— 链接到 `/settings/llm`。可关闭。 |
| 自主性升级提示 | 分层刚从 ZERO 升级到 LOCAL/CLOUD，首次会话 | 紫色模态 | "AI now available. Choose starting mode: [Assist (recommended)] [Semi-auto]"。模态框，关闭即保持 `manual`。 |
| LLM 服务商不可达 | 最近 3 次调用失败 | 红色常驻 | "LLM provider unreachable. Last successful call N min ago. [Open Settings]" —— 未解决前不可关闭。 |
| MCP 服务商不可用 | 单个服务商健康检查失败 | 琥珀色 | 不是全局横幅 —— 在 Integrations 页作为单卡警告出现，并在 topbar 显示健康圆点指示。 |

横幅状态由 Zustand store `useBanners` 管理 —— 来源：能力变更事件、`/health` 轮询、WS 事件。

---

## 2. 外壳组件

### 2.1 侧边栏（`components/shell/Sidebar.tsx`）

宽 224px，全高，深色背景，除 `nav` 主体区外不滚动。

**分区（自上而下）：**
1. **品牌**：`divine` logo（等宽，加粗的 "test" 部分为强调绿色）+ 通知铃按钮
2. **工作区选择器**：头像 + 名称 + chevron，点击打开 WorkspaceSwitcher 浮层
3. **导航**（可滚动）：分组 —— Workspace / Testing / Insights / Config
4. **底部用户区**：头像 + 名称 + 角色 + 设置图标

**导航项**：图标（14px）+ 文案 + 徽标（计数或实时圆点）。

状态：`route` 由 `usePathname()` 推导。当前项：背景 `var(--bg-elev-2)`，图标着强调色。

**实时圆点**：用于 "Test Runs"，存在活动执行时播放 `pulse 2s infinite` 动画。通过 WS 主题 `workspace:<id>` 订阅，监听 `run.started` / `run.completed`。

### 2.2 Topbar（`components/shell/Topbar.tsx`）

高 47px，下边框 `var(--border-subtle)`。

**左侧：** 面包屑（`Workspace › Section › Detail`）。末段用 `text-foreground` font-medium，其余为弱化色。

**右侧：** 搜索面板触发器（宽 220px，⌘K 提示）、帮助/通知图标、"+ New（新建）" 按钮。

搜索面板 = shadcn Command Dialog，覆盖快捷动作：导航、执行测试、询问智能体。

### 2.3 AiPanel（`components/shell/AiPanel.tsx`）

宽 380px，左边框 `var(--border-subtle)`，背景 `var(--bg-elev-1)`。

**能力门禁：**
- **ZERO 分层**：AiPanel **完全隐藏**。根网格变为 `224px 1fr`（侧边栏 + 主区占满）。主内容额外获得约 `~220px` 宽度（Tailwind 响应式类切换，或在根布局组件中用 `useCapabilities()`）。不留占位、不留空白 AI 区。
- **LOCAL/CLOUD + autonomy=manual**：面板为**只读历史** —— 输入器隐藏/禁用并带提示（"Switch to assist mode to enable AI composer"）。会话线程仍可见，用户可阅读历史会话的审计记录（若有）。
- **LOCAL/CLOUD + autonomy=assist**：输入器启用。每个需要副作用的智能体工具调用（MCP 调用、登记缺陷、写代码）都以**内联审批卡**出现在线程中："Agent wants to call `mcp.api.request POST /orders` — [Approve] [Reject] [Edit args]"。流式输出暂停，直到用户做出选择。
- **LOCAL/CLOUD + autonomy=semi_auto / auto**：仅 P0/P1 高风险才出审批卡；其余自动执行并显示记录卡（无按钮，只有状态）。

**分区：**
1. **头部**（47px）：智能体头像带绿色状态点，名称 "Divine Agent"，副标题显示 `{provider}:{model} · {autonomy_level} · N sessions`，历史记录 + 更多图标。含 `<AutonomyIndicator />` 徽章。
2. **线程**（可滚动）：按时间排列的消息 —— 基于 `assistant-ui` 的 `<Thread>` 组件，通过 CSS 变量覆盖适配深色主题 token（`--aui-bg`、`--aui-fg-1` 等 → 映射到我们的设计 token）
3. **输入器**（固定在底部）：模式选择器 + 文本框 + 附件按钮 + 发送（流式过程中为取消）

**消息类型：**
- 带角色标签的文本消息（USER / AGENT）—— 通过 SSE 流式输出
- 内联工具调用卡（终端风格、等宽、含状态 + 耗时 + 服务商名 `via playwright-mcp`）
- 内联**审批卡**（仅 assist 模式）：工具名 + 参数 JSON 预览 + Approve/Reject/Edit
- 建议芯片（可点击，带前缀图标）

**模式页签：** Agent（默认动作）、Generate（生成测试用例）、Ask（仅 RAG 问答 —— 若 embeddings backend=`none` 则回退到 FTS）。

**流式传输：**
- **token 流优先用 SSE**（更简单、无需 WS 重连逻辑、浏览器原生 `EventSource`）。端点：`POST /agent/sessions/:id/messages` → `text-delta` 事件流。
- **WS 用于工具调用事件**与多客户端同步（例如会话在另一个页签中运行）：通过 FastAPI WebSocket 订阅房间 `agent-session:<id>`。事件：`tool.requested`、`tool.executed`、`tool.failed`、`approval.required`。
- **流式过程中的取消按钮** —— `POST /agent/sessions/:id/cancel` → 服务端中止 LangGraph 节点并关闭 SSE。

**持久化：** 每个路由一个线程 —— 用户切换页面时，面板切换到另一个会话（多为历史对话的只读记忆）。

参见：[AI_AGENT.md](../AI_AGENT.md)、[AUTONOMY.md](../AUTONOMY.md)。

---

## 3. 界面规格

### 3.0 公开认证路由

#### 登录（`/login`）

M1e 让邮箱/密码登录成为主路径。该界面是一个紧凑的居中认证表单，复用现有深色 token：

- 品牌标记 `divine`
- 邮箱输入框
- 密码输入框
- 主按钮 "登录（Sign in）"，提交到 `/auth/cookie/login`
- 凭据无效时的内联错误
- 仅在配置了 OAuth 时出现的次要 Google OAuth 按钮

不渲染公开自助注册。新用户通过邀请链接加入。

#### 接受邀请（`/accept-invite?token=...`）

公开邀请路由：

- 通过 `/api/v1/invitations/validate` 校验 token
- 显示工作区名称、被邀请邮箱与角色
- 收集显示名与密码
- 提交到 `/api/v1/auth/accept-invite`
- API 设置会话 cookie 后重定向到 `/dashboard`
- token 过期、被撤销、已被接受或非法时，渲染错误状态而不是表单

#### 账号密码

Settings -> Account 包含修改密码表单，有当前密码与新密码字段。若 `must_change_password=true`，登录后应用会把用户路由到该界面，并在密码修改完成前阻止正常导航。

#### 成员邀请

Workspace Settings -> Members 保留成员表格，并新增 ADMIN+ 的 "Invite（邀请）" 动作。邀请模态框收集邮箱与角色（`ADMIN`、`QA`、`VIEWER`），一次性返回可复制链接，并列出待处理邀请及其重发/撤销动作。

### 3.1 仪表盘

路径：`/dashboard`。组件：`app/(app)/dashboard/page.tsx`。

**页面头部：** 标题 "Dashboard（仪表盘）" + 绿色 "All systems healthy（系统全部健康）" 徽标。副标题："Selamat siang, {firstName} — 这是你的测试质量快照。" 右侧动作："Last 7 days（最近 7 天）" 筛选、"Run gating suite（执行门禁测试集）" 主按钮。

**正文分区**（纵向堆叠，间距 18px）：

1. **KPI 网格**（4 列）：今日执行数、通过率、平均耗时、活跃 MCP 智能体。每卡内边距 14px，KPI 数值 24px 等宽数字，变化量带箭头图标。

2. **两列网格：**
   - 通过率图表（折线图，11 天窗口，强调绿描边，渐变填充）
   - 按测试集的覆盖率（每个测试集一条进度条）

3. **两列网格：**
   - 最近执行（5 条执行的迷你列表，带状态胶囊）
   - 智能体活动流（最近 30 分钟，按类型着色的图标）

4. **发布就绪卡片：** 仪表盘（120px 圆环）+ 5 项检查清单（✓ / ✗）

**数据：**
- `GET /api/v1/analytics/kpis?period=7d`
- `GET /api/v1/analytics/pass-rate?period=11d`
- `GET /api/v1/analytics/coverage`
- `GET /api/v1/runs?limit=5`
- `GET /api/v1/audit-logs?action=agent.*&limit=5`
- `GET /api/v1/analytics/readiness`

### 3.2 测试用例

路径：`/cases`。组件：`src/routes/(app)/cases.tsx`（TanStack Router）。

**顶部页签：** 全部 · 手动 · AI 生成 · MCP · 失败中 —— 带计数。**AI 生成页签在 ZERO 下隐藏**（不会存在 AI 来源的用例）。筛选按钮 + **拆分按钮** "生成（Generate）" 主 CTA + 与分层无关的 "测试策略（Test strategy）" 动作。

**拆分按钮 "生成（Generate）"（取代孤立的 "Generate with AI"）：**

主点击 → 打开 GenerateModal（默认确定性策略）。

下拉 chevron → 菜单项：
- `✨ Generate (AI)` —— 打开 GenerateModal 第 4 步 strategy=`ai_only`。**在 ZERO 下禁用**，附 `<DisabledTooltip reason="LLM not configured. Settings → LLM" />`。
- `{ } Generate from OpenAPI` —— 打开 GenerateModal 第 2 步 source=`openapi`，strategy 锁定为 `deterministic`。**始终可用**（ZERO 下也可用）。
- `● Record from browser` —— 打开浏览器录制流程（确定性）。**始终可用**。
- `🔗 Crawl URL` —— 打开启发式 URL 爬虫。**始终可用**。

ZERO 下：拆分按钮对 3 个确定性生成器**保持可见且可用**；只有 "Generate (AI)" 项被禁用。不要隐藏整个 CTA —— 那会让用户以为生成功能消失了。

参见：[GENERATORS.md](../GENERATORS.md)。

**布局：** 分栏。
- 左侧 280px：筛选输入框 + 树（测试集标题 + 用例项）
- 右侧 flex：详情面板

**树项**（等宽字体，但用例名为无衬线）：
- 状态圆点（按用例状态着色）
- ID `TC-1045`
- 名称
- 来源胶囊（MANUAL/AI/MCP/IMPORT）—— AI = 紫底，MCP = 蓝底
- 生效的测试方法胶囊（Black-box/Gray-box/White-box）；搜索行
  有方法筛选器，测试集标题显示其配置的默认值。

**详情面板分区：**
1. 工具栏：ID 徽标、来源、生效测试方法徽标、方法覆盖、
   独立的测试级别选择、状态、优先级，以及动作（Delete、Run now）
2. 头部：测试集 eyebrow、大标题（22px）、描述
3. 元数据卡：5 个字段（Owner、Suite、Generated by、Source、Avg duration），卡片布局
4. 步骤分区：标题 + "Add step（添加步骤）" + "AI: suggest edge cases（AI 建议边界用例）" 按钮，随后是编号步骤卡
5. **智能体洞察提示块**：紫色调卡片，带星芒图标 + 诊断文本

**测试策略对话框：** 基于仓库、可观测性与内部服务商访问信号生成的
确定性 ZERO 草稿；结构化风险评审；校验后的 JSON 编辑；批准/取代。
LOCAL/CLOUD 还会显示 "Enrich with AI"。测试方法与测试级别
始终作为两个独立字段呈现。

**步骤卡：** 编号圆圈 + 拖拽把手（GripVertical 图标，仅持久化步骤）+ 动作 + 预期（等宽，左侧绿边框 + "Expected" 标签）+ 可选代码片段

#### 3.2.0 步骤拖拽重排（M1-14）

持久化步骤（具有服务端分配的 `id`，而非 `__new__*` 草稿）可用 **dnd-kit**（`@dnd-kit/core` + `@dnd-kit/sortable`）拖拽重排。

**交互：**
- 每个步骤行左侧暴露 `GripVertical` 拖拽把手（仅持久化步骤可见，未持久化草稿隐藏）。
- 拖拽行时先在本地状态乐观重排（`arrayMove`），再通过 `PATCH /api/v1/test-cases/:id/steps/reorder` 提交，请求体为 `{ stepIdsInOrder: string[] }`（完整有序 id 列表，每个已有步骤恰好出现一次）。
- 服务端响应（`TestCaseDetail`）是事实来源 —— 成功后使查询失效。
- 出错时保留乐观更新（下次聚焦/失效时重新拉取服务端）；同时出现错误横幅。
- 若列表中存在草稿步骤（无服务端 id），该步骤禁用拖拽重排；其余持久化步骤仍可排序。
- 兼容 ZERO 分层：无 LLM、无能力门禁。

**API 契约：**
- `PATCH /api/v1/test-cases/{case_id}/steps/reorder` —— 请求体 `{ stepIdsInOrder: string[] }` —— 返回 `TestCaseDetail`。
- 错误：409（冲突 / 不匹配 —— 重复、缺失或未知 id）。

**组件：** `StepEditor`（`apps/web/src/components/cases/StepEditor.tsx`）用 `<DndContext sensors collisionDetection={closestCenter}>` + `<SortableContext items strategy={verticalListSortingStrategy}>` 包裹步骤列表。每个 `StepRow` 使用 `useSortable({id})`，CSS transform/transition 来自 `@dnd-kit/utilities`。

**数据：**
- `GET /api/v1/suites?projectId={current}`
- `GET /api/v1/test-cases?suiteId=...`
- `GET /api/v1/test-cases/:id`（选中的详情）
- `PATCH /api/v1/test-cases/:id/steps/reorder`（拖拽结束时）

#### 3.2.0a 多选列（用例列表）—— M1-15b

每个树项行前插入一个 `<Checkbox>`（无依赖的原生 `<input type="checkbox">` —— `apps/web/src/components/ui/checkbox.tsx`）。树头部出现全选复选框。

**头部复选框：**

- 当部分（而非全部）可见用例被选中时，呈不确定态。
- 选中数为 0 时点击 → 选中所有可见用例。
- 已有部分/全部行被选中时点击 → 全部取消选中。
- 标签：无选中时为 "Select all（全选）"，有选中时为 "N selected（已选 N 项）"。

**行内复选框：**

- 原生 `<input type="checkbox">`，用设计 token 着色（border-border、bg-bg-elev-2、accent-accent）。
- `onClick` 调用 `stopPropagation()` —— 点击复选框**不会**打开详情面板。
- `onCheckedChange` 在选中集合 `Set<string>` 中切换该用例的内部 `id`（UUID）。

**选中状态：**

- 保存在 `CasesBody` 的局部 React `useState<Set<string>>` 中 —— 键为 `case.id`（内部 UUID，而非 `public_id`），与批量端点期望一致。
- 点击显式 "Clear（清除）" 按钮时清空。不持久化到 URL。

**分层行为：** 无 —— 选中与分层无关。

#### 3.2.0b 批量操作吸底动作条 —— M1-15b

当 ≥1 行被勾选时出现（`data-testid="bulk-action-bar"`）。渲染在左侧树面板内，`sticky bottom-0`、`bg-bg-elev-2 border border-border`，与面板背景一致。选中为空时隐藏。

**布局（从左到右）：**

- 选中计数：`"N selected"`（等宽，`text-fg-3`）。
- 超限警告：N > 100 时显示 `"Max 100 at a time"`（琥珀色）。
- **动作控件：**
  - **删除按钮**（`data-testid="bulk-delete-btn"`）—— 使用延迟删除的撤销模式（与单用例删除一致）：`undoToast` 打开 8s 撤销窗口；只有在 toast 自动消失且未撤销时，才真正发出 `POST /api/v1/test-cases/bulk-update`（`action: "delete"`）。若用户点击 Undo，删除被取消（不存在批量恢复端点）。
  - **移动到测试集**（`data-testid="bulk-move-suite-select"`）—— 原生 `<select>`，数据来自 `useSuites()`。变更时 → `POST /test-cases/bulk-update`，体为 `{ action: "move_to_suite", ids, payload: { suiteId } }`。
  - **设置优先级**（`data-testid="bulk-priority-select"`）—— 原生 `<select>`，选项 P0/P1/P2/P3。变更时 → `POST /test-cases/bulk-update`，体为 `{ action: "set_priority", ids, payload: { priority } }`。
- **清除按钮**（`data-testid="bulk-clear-btn"`）—— 将选中集合重置为空。

**100 个 id 上限：**

- 选中数超过 100 时，Delete/Move/Priority 控件为 `disabled`。
- 计数区域以琥珀色显示 `"Max 100 at a time"`。
- 服务端同样强制（`400 BULK_LIMIT_EXCEEDED`）—— UI 阻止这次往返。

**API 契约：**
- `POST /api/v1/test-cases/bulk-update` —— 可辨识联合请求体（`BulkDeleteRequest | BulkMoveToSuiteRequest | BulkSetPriorityRequest | BulkAddTagsRequest | BulkRemoveTagsRequest`）—— 返回 `{ updated: number, auditIds: string[] }`。

**分层行为：** 无 —— 所有批量操作都是确定性的，兼容 ZERO。

#### 3.2.1 GenerateModal（Dialog）—— 旧版 4 步流程

> 注意：此流程已被 **3.2.1.5**（目标优先的 5 步流程）取代。本节保留为原始 HTML 原型（已删除）的历史参考；**v1.0 实现使用 3.2.1.5**。

shadcn Dialog，max-w 880px，max-h 88vh。（第 1-5 节与旧生成流程 —— 如需查看请翻阅 git 历史。）

#### 3.2.1.5 GenerateModal —— 目标优先的 5 步流程（v1.0）

shadcn Dialog，max-w 920px，max-h 90vh。头部有步骤指示器。

**第 1 步：你在测什么？** —— 6 张卡片网格（3×2）：

| 卡片 | Target kind | 默认 MCP |
|------|-------------|-------------|
| 🧩 后端 API（Backend API） | `BE_REST` / `BE_GRAPHQL` / `BE_GRPC`（从来源自动识别） | `api-mcp` |
| 🌐 前端 Web（Frontend Web） | `FE_WEB` | `playwright-mcp` |
| 📱 移动端（Mobile） | `FE_MOBILE` | `appium-mcp` |
| 🗄️ 数据库（Database） | `DATA` | `postgres-mcp` |
| ☁️ 基础设施（Infrastructure） | `INFRA` | `kubernetes-mcp` |
| ✨ 混合 PRD 驱动（Mixed PRD-driven） | 由 PRD 解析得出多目标 | 每步动态 |
| 🔌 自定义 MCP（Custom MCP） | `CUSTOM` | 用户自选 |

**ZERO 行为：** "Mixed PRD-driven" 与 AI 驱动的卡片**置灰**，附 `<DisabledTooltip reason="Requires LLM. Settings → LLM" />`。后端/前端/DB/基础设施/自定义 MCP 仍可用于确定性生成器。

选中卡片 = 绿色调 + 强调色边框。

**第 2 步：来源输入** —— 内容取决于第 1 步选择的目标：
- 后端 API → OpenAPI URL / 粘贴 spec / GraphQL schema URL
- 前端 Web → URL + 深度 + 认证方式（none / cookie / bearer / OAuth）
- 移动端 → 上传 APK / iOS bundle / Appium capabilities
- 数据库 → 连接串（强制只读角色）+ schema 选择器
- 基础设施 → kubeconfig namespace + 资源选择器
- 混合 PRD → markdown/text 文本域（粘贴 PRD/用户故事）
- 自定义 MCP → MCP 服务端 URL + 工具发现预览

**第 3 步：MCP 服务商** —— 按路由表自动选中（Settings → MCP Routing）。"Change" 按钮 → 选择器，列出**与 target_kind 兼容**的已注册服务商（已筛选，按健康度 + 最近使用排序）。用户也可内联添加自定义（链接到 Integrations → MCP Servers → Add Custom）。

展示：每个服务商一个 `<McpProviderPill>`，含健康圆点 + 传输方式（stdio/SSE/WS）+ 版本。

**第 4 步：生成策略** —— 单选：
- ⚙️ **确定性（Deterministic）**（ZERO 下默认；始终可用）—— 使用与目标匹配的生成器（OpenAPI/Recorder/Crawler）。不调用 LLM。
- ✨ **AI 增强（AI-enrich）**（需要 LLM）—— 确定性基线 + LLM 补充（边界用例、负向路径、fuzz 提示）。
- 🤖 **仅 AI（AI-only）**（需要 LLM）—— 完全由 LLM 驱动（PRD 解析、语义爬取、MCP 工具探索）。

非 `Deterministic` 的策略单选在 ZERO 下禁用并带提示。默认选择随分层自适应：ZERO=`deterministic`，CLOUD/LOCAL=`ai_enrich`。

**第 5 步：评审与批准** —— 生成用例的流式预览列表。每行：
- 复选框（默认勾选）
- ID 占位、标题（点击可内联编辑）
- 来源胶囊（DETERMINISTIC / AI / MIXED）
- 步骤数 + 预估运行时长
- "Expand（展开）" → 在侧边抽屉中查看完整步骤

用户可取消勾选不需要的行并内联编辑标题。点击 "Add N to suite（把 N 个加入测试集）" → POST `/test-cases` 批量。

**底部：**
- 左：`ai_only` / `ai_enrich` 的**成本估算芯片** —— 由 LiteLLM 模型价格 × 预估 token 计算。格式：`~$0.04 · ~4.2k tokens`（`<CostChip>` 组件）。ZERO + 确定性 → 隐藏。
- 右：Cancel + Generate（主按钮）/ "Add N to suite"（第 5 步有结果时）

**生成流程：**
1. 点击 Generate → POST `/agent/generate/cases`，体含 `{ targetKind, source, mcpProvider, strategy }`（SSE）
2. 每个 `case` SSE 事件以滑入动画插入到第 5 步列表顶部
3. `complete` 事件后，把 Generate 按钮替换为 "Add N to suite"
4. 用户取消勾选后点击 Add → 调用 POST `/test-cases` 批量端点并带上 `agentSessionId`（用于可复现性追踪）

前置能力检查：若 strategy ∈ {`ai_only`, `ai_enrich`} 但 tier=ZERO，"Generate" 按钮禁用，并显示内联横幅 "AI strategy requires LLM config — switch to Deterministic or [Configure LLM]"。

#### 3.2.2 步骤编辑器

组件：`src/components/cases/StepEditor.tsx`。在详情面板第 4 节（步骤分区）渲染每步骤卡片，取代旧布局中的简易"步骤卡"。

**每步骤字段：**
- `action` —— 文本（单行输入，自然语言："以用户 X 登录"）
- `expected` —— 文本（多行，等宽）
- `code` —— **Monaco 编辑器**（TS/Python），最小高度 6 行，按 `mcpProvider.language` 提示做语法高亮，失焦自动格式化
- `mcpProvider` —— 与 `targetKind` 兼容的已注册服务商下拉
- `targetKind` —— ENUM 下拉，**由所选 `mcpProvider` 自动填充**但**允许覆盖**（高级开关）
- `executable` —— 计算得出的徽标（见下方指示器）

**视觉指示器：**
- 🔴 若 `step.executable = false`（= `code IS NULL AND (tier=ZERO OR action IS NULL)`），显示**红色徽标 "Needs code（需要代码）"**
- 🟢 可执行时显示绿色对勾
- 🟣 由 AI 生成时显示紫色 `<SourcePill source="AI">`

**拖拽把手：** 卡片左侧，6 点握把图标，dnd-kit `useSortable` hook。重排更新 `step.order` 字段，通过 PATCH `/test-cases/:id/steps/reorder`（批量）持久化。

**每步骤动作（步骤卡右上角工具栏）：**
- **"Translate to code（转换为代码）"** 按钮（AI 驱动，需要 LLM）—— 以 MCP 工具 schema 为上下文，用 LLM 把 `action` 自然语言转换为 `code`。`<Gated feature="ai_translation">`。POST `/agent/translate/step`。结果就地填入 Monaco 编辑器；用户复核后保存。
- **"Test step now（立即试跑该步骤）"** —— 用当前 `code` **调用一次** MCP 工具，在步骤下方的内联抽屉中展示工具输出（日志 + 返回值 + 截图，若有）。**不会**创建执行记录（临时试跑）。端点：`POST /steps/test-once`。所有分层可用。
- "Delete step（删除步骤）"（垃圾桶图标，需确认）
- "Duplicate step（复制步骤）"

**混合 MCP 指示器：** 若某测试用例的步骤含 ≥2 个不同 `mcpProvider` 值，详情面板头部显示芯片 `Mixed MCP: api-mcp + playwright-mcp + postgres-mcp`（等宽，蓝色调）。

参见：[MCP_PLUGINS.md](../MCP_PLUGINS.md)、[GENERATORS.md](../GENERATORS.md)。

### 3.3 测试执行

路径：`/runs`（列表）与 `/runs/[id]`（详情）。组件：`app/(app)/runs/[[...id]]/page.tsx`。

**顶部汇总条：** "Active right now（当前进行中）" 仪表盘（N 个活跃 + 槽位占用柱状图）+ 5 个计数块（Today、Passed、Failed、Avg duration、Queue）。

**下方布局：** 分栏。
- 左侧 260px：可滚动的执行列表。每项：状态圆点 + 名称，等宽元信息行（ID、分支、耗时），带通过/失败/总数的进度条。
- 右侧：执行详情

**执行详情分区：**
1. 头部：状态徽标 + ID + 触发来源 + Cancel/Re-run/Fullscreen 动作
2. 标题 + 元信息行（branch@commit、env、耗时、MCP 会话）
3. 生命周期发布覆盖率时的归一化行/分支覆盖率行
4. 页签：Logs · Steps · Artifacts · Browser · Network
5. 主体：左侧日志与右侧浏览器预览（右 280px）分栏

**日志面板：** 等宽，近黑背景 `#060606`，内边距 14px。每行：时间戳（灰）+ 级别胶囊（INFO/PASS/WARN/FAIL 着色）+ 消息（白色，可含 `.hl` 与 `.dim` span）。

**浏览器预览：** 模拟窗口外框（红/琥珀/绿圆点 + URL 栏）+ 截图区 + 步骤跟踪器（等宽，当前步骤带强调色边框）。

**通过 WS 流式输出日志：**
```ts
useEffect(() => {
  const socket = wsClient.subscribe(`run:${runId}`);
  socket.on('run.step.log', (line) => appendLog(line));
  socket.on('run.step.completed', updateStep);
  socket.on('run.completed', refreshSummary);
}, [runId]);
```

### 3.4 缺陷

路径：`/defects`。组件：`app/(app)/defects/page.tsx`。

**页面头部：** 标题 + 未关闭计数徽标 + "9 auto-filed by agent（智能体自动登记 9 条）" 徽标。

**正文：** 纵向堆叠的缺陷卡片（间距 14px）。

**缺陷卡：**
- 顶行：严重度徽标 + Jira 链接芯片（等宽，蓝色调）+ 存在时长 + 标题 + "View in Jira" + "Re-run" 按钮
- 两列主体：
  - 堆栈（等宽，近黑背景，`AssertionError` 行标红）
  - **智能体诊断**（紫色调卡片，带星芒图标 + 诊断文本）
- 底行：关联的测试用例、执行、组件、负责人

**数据：**
- `GET /api/v1/defects?status=open&sort=createdAt:desc`

#### 3.4.1 可交互缺陷卡（M1d-20..M1d-28）

缺陷卡在网格中直接可编辑 —— 常见 QA 分诊无需打开详情抽屉。所有编辑走 PATCH `/api/v1/defects/:id`（乐观更新，4xx/5xx 时回滚 toast）。

**内联控件（各卡顶行，替代原静态徽标）：**

| 控件 | 组件 | 行为 |
|---------|-----------|----------|
| 状态下拉框 | shadcn `<Select>`，枚举 `OPEN` / `IN_PROGRESS` / `RESOLVED` / `CLOSED` / `WONT_FIX` | 流转按 `OPEN → IN_PROGRESS → RESOLVED → CLOSED → WONT_FIX`（正向）。**角色 ≥ QA** 允许反向流转，需确认对话框（"Reopen this defect? Move CLOSED → IN_PROGRESS"）。角色为 DEV/VIEWER 时反向选项禁用，附 `<DisabledTooltip reason="QA role required to reopen">`。 |
| 负责人选择器 | shadcn 组合框，覆盖工作区用户 + 哨兵值 `"Unassigned"` | 按姓名/邮箱搜索。显示头像 + 姓名。变更 → PATCH `assigneeId`。 |
| 严重度编辑 | shadcn `<Select>`，枚举 `LOW` / `MEDIUM` / `HIGH` / `CRITICAL` | 徽标颜色立即更新（`text-fg-3` / `text-amber` / `text-red` / `text-red` 加粗）。 |
| "Sync to tracker" 按钮 | 次要按钮，带跟踪器 logo（Jira/Linear/GitHub） | **仅当本工作区已连接集成时启用**。禁用态用 `<DisabledTooltip reason="No tracker connected. Settings → Integrations">`。标签动态显示跟踪器名："Sync to Jira"、"Sync to Linear" 等。点击 → POST `/api/v1/defects/:id/sync`，体 `{ tracker: 'jira' }`；成功 → 带外链的 toast（"Filed as PROJ-1234 [Open in Jira ↗]"）。 |

**"Auto-filed" 徽标：** 当 `defect.created_by === 'system'` 时，标题旁出现小号紫色胶囊 `AUTO`（等宽，`text-violet bg-violet/10 border-violet/20`）。悬停提示："Filed automatically by {ruleEngine|agent} on {timestamp}"。

#### 3.4.2 筛选芯片（网格上方）

页面头部与缺陷卡网格之间的一行吸顶筛选芯片：

| 芯片 | 类型 | 多选 | 行为 |
|------|------|--------------|----------|
| 状态 | 多选芯片组 | 是 | OPEN / IN_PROGRESS / RESOLVED / CLOSED / WONT_FIX。默认：`OPEN`。 |
| 严重度 | 多选芯片组 | 是 | LOW / MEDIUM / HIGH / CRITICAL。 |
| `assigneeMine` 开关 | 单个开关胶囊 | 不适用 | "Assigned to me（指派给我）"开/关。按用户经 localStorage 持久化。 |
| "Auto-filed only" 开关 | 单个开关胶囊 | 不适用 | 开启时筛选 `created_by=system`。 |

芯片驱动 `GET /api/v1/defects?...` 查询串。激活芯片用 `bg-accent-dim text-fg-1 border-accent/30`。未激活：`bg-elev-2 text-fg-3 border-border`。任一芯片激活时，右端出现 "Clear filters（清除筛选）" 链接。

**分层行为：** 缺陷卡的全部交互都是确定性的，兼容 ZERO。卡片内部的智能体诊断区仍按 § 3.9 门禁。

### 3.5 分析

路径：`/analytics`。组件：`app/(app)/analytics/page.tsx`。

**三仪表盘行：** 发布就绪、测试覆盖率、通过率（7d）。每个 = 小号径向仪表盘 + 标签 + 副标签。

**两列行：** 通过率趋势（折线图）+ 不稳定用例列表（前 5）。

**热力图卡：** 14×20 网格（14 天 × 20 小时），单元格颜色深浅对应执行数。图例（Less → More）+ 峰值小时标注。

### 3.6 可追溯性

路径：`/trace`。组件：`app/(app)/trace/page.tsx`。

**顶部提示块：** 星芒图标 + 汇总行（"6/6 requirements have linked test cases · 2 with open defects"）+ "Find gaps（查找缺口）" 按钮。

**三列网格卡：**
- 第 1 列：需求列表。点击会在第 2-3 列高亮关联项。
- 第 2 列：测试用例 —— 关联行加强调色调背景。
- 第 3 列：缺陷 —— 关联行加强调色调背景。

每项显示：ID（等宽）、标题、状态徽标、来源/严重度指示。

### 3.7 集成

路径：`/integrations`。组件：`src/routes/(app)/integrations.tsx`。

**顶部页签：** 全部 · CI/CD · Issue Tracker · Notifications · **MCP Servers** · API Discovery。

**正文（按分类分区）：** eyebrow 标签 + 三列集成卡网格。

**集成卡：**
- Logo 方块（32×32）+ 名称 + 分类 + 状态徽标（connected / off）
- 描述文本
- 底部：连接起始元信息 + "Configure" 或 "Connect" 按钮

MCP 服务商的 logo 底为绿色调（高亮）。"MCP Server" 分区在分类标签旁显示 "Agent runtime" 徽标。

#### 3.7.1 集成卡动作（Connect / Configure / Disconnect）

每张集成卡底部按钮随状态变化 —— 一个工作区对每种集成类型最多保留一份配置（多跟踪器行为见 § 3.7.4 默认跟踪器开关）。

| 状态 | 按钮 | 点击动作 |
|-------|--------|--------------|
| 未连接 | "Connect"（主按钮，`bg-accent`） | 打开对应类型的配置对话框（§ 3.7.2）。 |
| 已连接且健康 | "Configure"（次要）+ 小号 ⋯ 溢出 → "Disconnect" | Configure → 打开预填对话框（密钥打码）。Disconnect → 确认浮层，随后 `DELETE /api/v1/integrations/:kind`。 |
| 已连接但不健康 | "Configure" + 红色状态点 | 悬停圆点 → 显示 `test-connection` 最近错误的提示。 |

状态徽标沿用别处一致使用的绿/琥珀/红圆点范式（见 § 4.13 McpProviderPill 语义）。

#### 3.7.2 各类集成的配置对话框

shadcn `<Dialog>`，max-w 560px。按集成类型的字段集：

| 类型 | 字段 | 说明 |
|------|--------|-------|
| **Jira** | `url`（文本）、`email`（文本）、`token`（密码，只写）、`auth_type`（选择：`basic` / `pat` / `oauth_token`） | OAuth 回调流程由 § 3.7.5 处理。 |
| **Linear** | `pat`（密码，只写，`lin_api_...`） | |
| **GitHub** | `app_id`（文本）、`installation_id`（文本，可选）、`private_key`（上传 PEM `.pem` 文件） | PEM 在服务端以 AES-GCM 加密存储。 |
| **Slack** | `webhook_url`（密码，只写） | URL 保持机密（仅用于投递）。 |
| **GitLab** | `url`（文本，默认 `https://gitlab.com`）、`project_id`（文本）、`webhook_secret`（密码，只写） | |

所有对话框共有：

- 所有密钥字段使用 `<input type="password">`。Configure 模式下打开时字段为占位 `"••••••••"`；只有轮换时才输入新值。
- **"测试连接（Test connection）"** 按钮（位于底部 Cancel 左侧）→ `POST /api/v1/integrations/:kind/test-connection`，请求体 = 当前表单草稿（服务端从不持久化）。返回 `{ ok, latencyMs, detail }`。按钮下方显示内联结果条：
  - 成功：绿色胶囊 `Connected · 320ms · {detail}`（例如 "user: divine"、"repo: org/proj"）。
  - 失败：红色胶囊 `Failed · {reason}`（由服务端错误码映射）。
- **"设为默认跟踪器（Set as default tracker）"** 开关（按类型，仅跟踪器类型：Jira / Linear / GitHub / GitLab）—— 见 § 3.7.4。
- 保存 → `POST /api/v1/integrations/:kind`（新建）或 `PATCH /api/v1/integrations/:kind`（更新）；密钥静态加密 AES-GCM。

#### 3.7.3 测试连接 API 契约

端点：`POST /api/v1/integrations/:kind/test-connection`（完整 schema 见 API.md 修正）。请求体与保存 schema 一致；响应形状：

```json
{ "ok": true, "latencyMs": 320, "detail": "Authenticated as divine@example.com" }
```

失败时使用 `{ "ok": false, "errorCode": "INVALID_TOKEN" | "UNREACHABLE" | "FORBIDDEN", "message": "..." }`。

UI 把 `errorCode` 映射为可操作提示（"Check API token" / "Provider unreachable, check URL" / "Token lacks required scopes"）。

#### 3.7.4 默认跟踪器开关

跟踪器类型的对话框（Jira / Linear / GitHub / GitLab）内有 "Set as default tracker for this workspace" 开关。**每个工作区只有一个默认跟踪器** —— 打开一个会自动关闭此前的默认项（toast："Default tracker changed: Jira → Linear"）。

默认跟踪器是以下动作的投递目标：

- 自动登记的缺陷（规则式或 AI）—— `created_by=system` 的缺陷流向此处，除非按测试集覆盖。
- 缺陷卡上的 "Sync to tracker" 按钮（§ 3.4.1）—— 标签更新为默认跟踪器名。

若未设置默认跟踪器，"Sync to tracker" 按钮保持禁用，附 `<DisabledTooltip reason="No default tracker. Settings → Integrations">`。

通过 `PUT /api/v1/integrations/:kind/default` 持久化。

#### 3.7.5 OAuth 回调路由

路径：`/integrations/oauth-callback`。组件：`src/routes/integrations/oauth-callback.tsx`。独立路由（无应用外壳），满幅。

为任意跟踪器类型处理未来的 OAuth 流程。对 M1d 而言，**所有流程都是 token 式**，因此该回调是**占位实现**：

- 读取 URL 查询参数：`?state=...&code=...&error=...&error_description=...`。
- 若存在 `error` → 渲染错误卡：标题 "Connection failed"，正文 = `error_description`，主 CTA "Back to Integrations"（→ `/integrations`）。
- 若存在 `code` → 渲染成功卡："Connection successful. You can close this window." + 若在弹窗中打开则在 3s 后尝试自动关闭（`window.close()`），否则显示 CTA "Back to Integrations"。
- M1d 在此不做真实 token 交换 —— 占位文案原样回显来源参数以便调试。

布局：480px 宽的居中卡片，深色背景，顶部 logo。无侧边栏/topbar（此路由在应用外壳之外）。

#### 3.7.6 Settings → LLM

路径：`/settings/llm`（Settings 布局中的子路由 —— Settings 侧边栏使用 shadcn 垂直 `<Tabs>` 或二级导航）。

**能力：** 该页面在所有分层下**始终可用**（它正是用户从 ZERO 升级到 LOCAL/CLOUD 的入口）。

**表单布局：**
0. **认证方式** —— 显示在服务商下拉框*之下*，且仅对可经由多种方式接入的
   服务商出现。OpenAI 提供 "Paste a key" 或
   "Sign in with ChatGPT"；Google 提供 "Paste a key"（AI Studio）或 "Sign in
   with Google"（Vertex）。其他服务商只需密钥，完全不渲染单选组。
   同一时间只挂载一个表单主体。

   用户选择的厂商并不总是最终存储的服务商键 ——
   登录 Google 存储 `google-vertex`，登录 ChatGPT 存储 `chatgpt`。该
   映射关系、以及每个键如何以人类可读方式呈现，放在
   `apps/web/src/lib/llm-vendors.ts`；任何界面都不打印原始服务商键。
1. **服务商下拉框** —— LiteLLM 支持列表，带分组：
   - *Cloud* —— Anthropic / OpenAI / Google Gemini / Groq / OpenRouter / Bedrock / Vertex / DeepSeek / xAI / Mistral / Cohere / ...
   - *Local* —— Ollama / llama.cpp / vLLM / LM Studio / Text Generation Inference
   - `none`（= ZERO 分层）
2. **API Key** —— `<input type="password">`，只写。后端从不返回既有密钥（返回打码的 `sk-...xxxx`）。占位文案 "Paste new key to update"。
3. **Model** 选择 —— 由服务商动态填充（懒加载 `/llm-config/models?provider=...`）。本地服务商允许自由文本输入。
4. **高级（可折叠）：**
   - `temperature`（滑块 0-2，默认 0.2）
   - `max_tokens`（数字，默认为服务商上限）
   - `base_url` 覆盖（用于 OpenAI 兼容的本地服务、自定义代理）
   - `timeout_ms`（默认 60000）

**动作：**
- **"测试连接（Test connection）"** 按钮 → `POST /workspaces/:id/llm-config/test`（体 = 表单草稿）→ 显示结果：`Connected · latency: 320ms · first-token: 180ms · model echoed: claude-sonnet-4-5`。失败时显示错误 + 建议（"Check API key" / "Provider unreachable"）。
- **"保存（Save）"** → 加密持久化（AES-GCM）；服务端触发分层解析；闪现成功 toast "AI features enabled" + 弹窗征询 "Upgrade autonomy from manual → assist? [Yes, recommended] [Stay manual]"
- **"重置为零（Reset to ZERO）"** —— 底部的红色破坏性按钮（`<Button variant="destructive">`），确认框 "This will disable all AI features. Existing AI-generated test cases stay. Continue?" → POST `/workspaces/:id/llm-config`，体 `{provider: 'none'}`。

参见：[CAPABILITY_TIERS.md](../CAPABILITY_TIERS.md)。

#### 3.7.7 Settings → Automation

路径：`/settings/automation`。

**能力：** ZERO 分层下隐藏（自主性锁定为 `manual` —— 无从选择）。LOCAL/CLOUD 下显示完整 UI。

**单选组：** 4 个自主级别（见 [AUTONOMY.md](../AUTONOMY.md)）：

| 级别 | 标题 | 要点文案 |
|-------|--------|-------------|
| `manual` | "Manual — human-driven（手动 —— 人工驱动）" | • AI 面板只读<br>• 不自动生成、不自动执行<br>• 仅把 AI 当参考时使用 |
| `assist` ⭐ | "Assist — AI proposes, human approves（辅助 —— AI 提议，人工批准）"（默认） | • AI 起草测试用例，由你批准<br>• 智能体每次调用工具前先询问<br>• 诊断在关闭前等待复核 |
| `semi_auto` | "Semi-auto — agent acts, human supervises P0/P1（半自动 —— 智能体行动，人工监督 P0/P1）" | • P2/P3 用例自动批准，P0/P1 受门禁<br>• 完整的智能体执行与重试策略<br>• FLAKE 自动重跑，REGRESSION 阻断发布 |
| `auto` | "Auto — fully autonomous (production CI)（全自动 —— 完全自主，生产 CI）" | • 所有用例自动批准<br>• 不稳定时自愈（v1.x）<br>• 如启用则自动合并修复 PR |

各分层默认选择：ZERO → `manual`（锁定）；LOCAL/CLOUD 首个会话 → `assist`。

**可折叠的按特性覆盖项**（高级区，面向高级用户）：
- 生成：按优先级 `auto-approve`（P0/P1/P2/P3 开关矩阵）
- 执行：`retry on flake`（0-5）、`block on regression`（开关）
- 诊断：`auto-close FLAKE`（开关 + N 次成功重试阈值）
- 缺陷登记：`auto-merge fix PR`（开关，需要 PR 代码生成 v1.x）

底部 **"审计日志（Audit log）"** 链接 → `/settings/audit?filter=autonomy.changed`。显示历史自主性变更（谁、何时、从→到）。

**确认规则：** 从 `assist` 改为 `semi_auto` 或更高需要**键入确认**（"type SEMI_AUTO to confirm"）。降级不需要键入。

#### 3.7.8 Settings → 审计日志

路径：`/settings/audit`。组件：`src/routes/(app)/settings/audit.tsx`。**仅管理员路由** —— 角色低于 admin 时渲染 `<EmptyState>`，文案 "Audit log requires admin role" + 返回链接。

**布局：**

- 页面头部（18px 标题）"Audit log（审计日志）" + 副标题 "Workspace mutations and security-relevant events"。
- 筛选栏（吸顶，`border-b border-border`，内边距 14px）：
  - `action` glob 输入框 —— 文本，接受 `*` 通配（例如 `autonomy.*`、`defect.created`、`mcp.*.health`）。
  - `actor` 组合框 —— 搜索工作区用户 + `system` 哨兵 + "Any"。
  - `resource_type` 选择 —— 枚举（`test_case` / `suite` / `run` / `defect` / `mcp_provider` / `integration` / `workspace` / `llm_config` / `autonomy` / "Any"）。
  - 日期范围选择器（shadcn `<DateRangePicker>`）—— 默认 "Last 7 days"。
  - "Clear" 链接、"Export CSV" 次要按钮（调用 `GET /api/v1/audit-logs?...&format=csv`）。
- **虚拟化表格**（TanStack Virtual `useVirtualizer`，行高 44px）：

| 列 | 宽度 | 内容 |
|--------|-------|---------|
| When | 160px | `formatDistanceToNow(ts)` + 悬停显示 ISO 时间戳提示（等宽）。 |
| Actor | 180px | 头像 + 名称；`system` 时显示星芒图标 + "System"。 |
| Action | 220px | 等宽代码风格芯片（例如 `defect.status.changed`）。 |
| Resource type | 120px | 枚举胶囊。 |
| Resource ID | 160px | 等宽链接 → 资源详情（例如 `TC-1045` → `/cases/TC-1045`）。 |
| Diff | 80px | "View diff" 按钮 → 打开抽屉（见下文）。 |

**Diff 抽屉：** shadcn `<Sheet side="right" className="w-[640px]">`。并排（或统一视图）显示改动前后的 JSON。使用 JSON diff 渲染器，新增用 `bg-accent-dim`，删除用 `bg-red/10`。头部：谁、何时、动作、资源链接。

**分页：** 基于游标的 `GET /api/v1/audit-logs?cursor=...&limit=100`。虚拟器触底时触发无限滚动；表格下方保留 "Load more" 兜底按钮。

**无分层门禁** —— 审计日志是确定性的。

#### 3.7.9 Settings → 工作区

路径：`/settings`（设置根页面）。组件：`src/routes/(app)/settings/index.tsx`。顶部页签（shadcn `<Tabs>`）：

**页签 1：General（通用）**

| 字段 | 可编辑角色 | 说明 |
|-------|-------------|-------|
| 工作区名称 | OWNER、ADMIN | 文本输入；PATCH `/api/v1/workspaces/:id` |
| Slug | 无人（仅展示） | 等宽，不可变。提示："Slug is immutable after creation." |
| 描述 | OWNER、ADMIN | 多行文本域，上限 500 字符 |
| 默认 LLM 服务商芯片 | 无人（只读） | `<TierBadge>` 样式芯片，显示由 capability resolver 解析出的 `${DIVINE_LLM_PROVIDER}`。悬停："Set via env. See Settings → LLM to configure workspace override." 链接到 § 3.7.6。 |

**页签 2：Members（成员）**

- "Invite member（邀请成员）" 按钮（右上）→ 打开对话框：`email` 输入 + `role` 选择（`OWNER` / `ADMIN` / `QA` / `DEV` / `VIEWER`）。提交 → `POST /api/v1/workspaces/:id/invitations`。成功 toast "Invitation sent"。
- 成员列表表格：

| 列 | 内容 |
|--------|---------|
| User | 头像 + 名称 + 邮箱 |
| Role | 内联 `<Select>`（OWNER、ADMIN、QA、DEV、VIEWER）；PATCH `/api/v1/workspaces/:id/members/:userId` |
| Joined | 相对时间戳 |
| Actions | "Remove" 按钮 → 确认浮层 → `DELETE /api/v1/workspaces/:id/members/:userId` |

**自我保护规则：**
- 当前用户若为工作区 OWNER，**不能移除自己**。Remove 按钮禁用，附 `<DisabledTooltip reason="OWNER cannot remove self. Transfer ownership first.">`。
- 当前用户**不能把自己的角色降级**到低于当前角色（UI 隐藏被禁止的选项）。

**页签 3：Danger Zone（危险区）**（仅 OWNER —— 非 OWNER 角色下整个页签隐藏）

- 破坏性样式卡片：`border-red/30 bg-red/5`。
- 标题："Delete workspace"。正文：关于级联的警告（测试用例、执行、缺陷、集成、审计日志在 30 天宽限期后全部清除）。
- **键入 slug 确认输入框：** 用户必须精确键入工作区 slug 才能启用 "Delete workspace permanently" 按钮（`<Button variant="destructive">`）。
- 点击 → `DELETE /api/v1/workspaces/:id` → 重定向到工作区选择器/新建工作区界面。Toast："Workspace {slug} scheduled for deletion in 30 days. [Undo]" —— 撤销按钮在宽限期内调用 `POST /api/v1/workspaces/:id/restore`。

**分层行为：** 所有工作区设置都是确定性的，兼容 ZERO。"默认 LLM 服务商芯片" 在 ZERO 下只显示 `none`，并链接到 Settings → LLM（§ 3.7.6）。

### 3.8 集成扩展 —— MCP Servers 页签

路径：`/integrations?tab=mcp`（3.7 页签的深链）。组件：`src/components/integrations/McpServersTab.tsx`。

**布局：**
- 顶部标题："MCP Servers" eyebrow + 计数 + "Add Custom MCP（添加自定义 MCP）" 按钮（主）
- 两个子分区：
  1. **内置服务商** —— 只读，不可删除。包含：`api-mcp`、`playwright-mcp`、`browser-use-mcp`、`postgres-mcp`、`mongo-mcp`、`mysql-mcp`、`graphql-mcp`、`grpc-mcp`、`appium-mcp`、`kubernetes-mcp`。显示 "BUNDLED" 徽标（灰）。
  2. **自定义服务商** —— 完整 CRUD。用户添加的 MCP 端点。

**单服务商卡：**
- Logo / 图标 + 名称 + 传输方式胶囊（`stdio` / `SSE` / `WS`）
- **健康状态胶囊** —— 绿色 "healthy"、琥珀 "degraded"、红色 "down"、灰色 "unchecked"。通过 WS `mcp.health.changed` 事件更新。
- 最近健康检查时间（相对，等宽）
- "Test connection" 按钮 → `POST /mcp/providers/:id/test` → 结果抽屉
- Tools 子页签 —— 切换 "Show discovered tools" —— 列出每个 MCP 工具的名称 + 描述 + JSON schema 预览。**仅开发模式，且受角色门禁**（`role=admin`）。
  - 每个工具有 "Try it" 表单（由 JSON schema 自动构建）→ 以临时上下文调用该工具，显示返回值。调试自定义 MCP 集成时很有用。
- Configure 按钮 → 打开编辑模态框（自定义项可编辑；内置项为只读查看）
- "Set as default for {target_kind}" 链接（可对应多个类型）

**"Add Custom MCP" 模态框：**
- 字段 1：`name`（slug）+ 显示名
- 字段 2：`kind` —— 该 MCP 可服务的目标类型多选（BE_REST / FE_WEB / DATA / INFRA / CUSTOM）
- 字段 3：`endpoint` URL 或可执行文件路径
- 字段 4：`transport` 单选 —— stdio / SSE / WebSocket
- 字段 5：`config` JSON 编辑器（Monaco，JSON 语法，按 schema 校验）
- 字段 6：`secrets` —— `key=value` 列表（只写，AES-GCM 加密；运行时作为环境变量传入）
- "Discover tools" 预览按钮 → 连接 MCP，列出暴露的工具
- Save → POST `/mcp/providers`

**底部的路由配置子分区：**
- 对每个 `target_kind`（BE_REST、FE_WEB、DATA、INFRA、CUSTOM 等）—— 可拖拽排序的服务商列表（首选 → 回退）
- 列表首个服务商 = GenerateModal 第 3 步的默认选中项
- 通过 PUT `/mcp/routing` 持久化

参见：[MCP_PLUGINS.md](../MCP_PLUGINS.md)。

### 3.9 执行详情 —— 诊断行为

在 3.3 测试执行详情基础上扩展："Steps" 页签中（或失败步骤下方的专区分区）增加一个感知能力的诊断卡。

**在 CLOUD / LOCAL 下（具备 `ai_diagnosis` 特性）：**
- **"Agent Diagnosis（智能体诊断）"** 卡 —— 紫色调，带星芒图标
- 内容：
  - 根因陈述（1-2 句）
  - 置信度评分（徽标：`High 92%` / `Medium 68%` / `Low 41%`）
  - 证据要点 —— 链接到具体日志行、栈帧、网络事件
  - "Suggested fix" 片段（可选，适用时）
  - "File defect" + "Mark flaky" + "Dispute diagnosis" 动作
- 若 autonomy ≥ assist 则流式生成；否则按需惰性生成（按钮 "Diagnose with AI"）

**在 ZERO 下（无 `ai_diagnosis`）：**
- **"Manual triage needed（需要人工分诊）"** 卡 —— 灰色调、中性
- 内容：
  - 自动归类的**规则式提示**（确定性分类器）：
    - "Possible flake — assertion timed out at retry attempt 2/3"（规则：超时断言 + 不稳定历史）
    - "Likely regression — same step passed in run #1234 yesterday"（规则：与最近一次通过执行做 diff）
    - "Network error — non-2xx response, check service availability"（规则：HTTP 状态 >= 500）
    - "Selector miss — element not found within timeout"（规则：Playwright `locator` 超时）
    - "Uncategorized — manual triage required"（兜底）
  - 自动归类标签：严重度猜测 + 类别
  - "File defect" + "Mark flaky" + "Add note" 动作
- 无流式、无 LLM 调用，瞬时完成。

视觉差异把分层显式表达出来 —— 不要隐藏灰色卡片假装诊断已经发生。

### 3.10 成本透明度

**v1.0（精简版）：**
- **执行详情头部的执行后脚注芯片：** `Used 4.2k tokens · $0.034 · 3 tool calls`（`<CostChip>`）。仅当 `tier != ZERO` 且该执行包含 AI 调用时可见。
- 点击芯片 → 侧边抽屉，展示明细：
  - 每条消息的 token 数 + 成本
  - 每次工具调用的延迟 + token
  - 总成本 vs. 剩余预算（若已设预算）
- ZERO 分层：芯片隐藏（无 LLM 成本）。在脚注处显示小号 `$0 · deterministic` 标签（低调）。

**v1.x（完整版）—— 预览，不在 v1.0 内：**
- 工作区计费页（`/settings/billing`）：按服务商 × 类型（generation/diagnosis/translation/chat）统计 7d / 30d 花费。堆叠柱状图 + 表格。
- **预算守护告警**（花费接近上限时）：
  - 80% → 琥珀色横幅 "Workspace spend at 80% of monthly budget"
  - 100% → 红色横幅 + 自动限速（autonomy 强制降为 assist，不再自动执行）
- 按用户的花费上限（管理员设定）。

参见：[API.md](../API.md) 的成本端点，[AI_AGENT.md](../AI_AGENT.md) 的 LiteLLM 成本跟踪。

### 3.11 文档与规格

路径：`/docs`。组件：`src/routes/(app)/docs.tsx`。

**正文：** 两列来源卡网格。每张卡：图标 + 名称 + 类型 + 元信息（例如 "Notion · 142 pages · indexed 2h ago"）+ 底部 "N test cases generated" + "Re-sync" 按钮。

说明：ZERO 分层下，"indexed" 状态只显示 FTS 索引状态（`fastembed` 语义索引隐藏 / 替换为 FTS 计数器）。若测试用例曾通过确定性 OpenAPI 生成器从 Docs 中存放的规格生成，"N test cases generated" 仍然有效。

### 3.12 收件箱

路径：`/inbox`。组件：`src/routes/(app)/inbox.tsx`。

> **已实现：** `WORKSPACE_INVITE`（M1e-9）与下述四个 ZERO 分层聚合项（M1e-9 后续）均为真实功能，由 `GET /inbox` 支撑。`AGENT_GENERATION`/`AGENT_DIAGNOSIS` 仍是线格式存根，等待 M1d/M2 的智能体事件聚合器。

**正文：** 堆叠的通知卡。每张卡：图标 + 标题 + 正文 + Review/Dismiss 按钮 + 时间戳。`WORKSPACE_INVITE` 卡额外显示到期倒计时，并把 Review/Dismiss 换成 Approve/Decline（见下）；其余真实类型保持禁用的 Review/Dismiss 占位，直到标记已读/忽略的端点存在。

条目类型取决于能力：
- ZERO：部署门禁失败（`DEPLOY_GATE_FAIL`，CI 触发的执行 FAIL/ERROR）、手动执行失败（`MANUAL_RUN_FAIL`）、MCP 健康告警（`MCP_HEALTH`，服务商报 `down`）、不稳定用例提升（`FLAKY_PROMOTION`，复用 M1-26 的不稳定判定 —— "当前不稳定"，而非持久化的状态迁移）、待处理的工作区邀请（`WORKSPACE_INVITE`，按调用者邮箱跨工作区，无能力门禁）
- LOCAL/CLOUD 追加：AI 生成待批准的用例（assist 模式）、待复核的自动诊断、待合并的 AI 修复 PR

**`WORKSPACE_INVITE` 批准/拒绝（M1e-9）：** 已注册的被邀请者能看到邀请人、目标工作区、授予角色与到期倒计时；Approve/Decline 调用 `POST /invitations/:id/approve|decline`，并使 Inbox 与 `/auth/me` 查询失效，从而工作区切换器无需手动刷新即可看到新加入的工作区。邀请方管理员的 Members 面板通过 `invitation.resolved` 工作区 WS 事件（`useWorkspaceStream`）在同一动作上实时刷新，而不必等待手动刷新。

### 3.11 截图比对 —— `components/runs/ScreenshotDiffViewer.tsx`

> **已实现（M12-1）：** 仅像素比对模式。感知模式为禁用存根，随 M12-2 的视觉 LLM 一同落地。

执行详情中用例证据面板的一个页签（"Diff"），用于比较同一测试用例内捕获的任意两张 **SCREENSHOT** 产物。

- **A/B 选择器：** 两个 `<select>` 下拉框，列出该用例的截图；默认取前两张。
- **模式切换：** `Pixel`（激活，ZERO 分层可用）| `Perceptual`（禁用 —— 随 M12-2 的视觉 LLM 落地，位于 `<Gated>` 之后）。
- **视图切换：** `Side`（并排）| `Overlay`（B 以 50% 叠在 A 上 —— 闪烁比对）| `Diff`（红色覆在变暗的未变像素上）。
- **差异徽标：** `X.X% pixel diff`，按阈值着色 —— accent（<1%）、amber（1–10%）、red（>10%）—— 复用 `StateDiff` 的配色范式。
- **比较范围：** 取较小的共同尺寸（交集），使滚动条宽度差异不会否掉一次有效比对。忽略 alpha（仅 RGB）。
- **空状态：** 用例内截图少于两张时显示 `EmptyState`（"Need at least 2 screenshots to compare"）。

无后端改动：复用 `GET /runs/:id/artifacts` + `GET /runs/:id/artifacts/:id`（预签名 URL）。尚无"基线"概念 —— 基线持久化与按用例的阈值调优是 M12-3 的后续工作。

---

## 4. 共享组件

> 组件名目录 —— 此处列出的名称与规格子节（含 M1d-20..M1d-28）引用的名称完全一致。新增组件时，先在本节登记，再从界面规格中引用其名称，而不是临时发明兄弟组件。

### 4.1 StatusBadge
Props：`status: 'pass' | 'fail' | 'warn' | 'info' | 'ai' | 'running' | 'neutral'`，可选 `label`。渲染带彩色圆点 + 标签的胶囊。

### 4.2 KpiCard
Props：`label, value, delta?, deltaDirection?, icon`。

### 4.3 SourceDot
极小的状态圆点，用于树形条目。颜色取自用例 `status`。

### 4.4 SourcePill
来源标签胶囊（MANUAL/AI/MCP/IMPORT），配以相应色调。

### 4.5 ProgressBar
轨道 + 填充。变体：default（accent）、warn（amber）、fail（red）。

### 4.6 Gauge / SmallGauge
SVG 径向仪表盘。传入 `value` 0-100。SmallGauge 变体（90×90）用于分析行。

### 4.7 ActivityRow
用于智能体活动流 + 收件箱。Props：`icon, tone, text, time, actions?`。

### 4.8 AgentInsightCallout
紫色调卡片，带星芒图标。用于把 AI 注释与内容并排呈现。

### 4.9 EmptyState
居中图标 + 标题 + 副标题 + 可选 CTA。任何列表为空时使用。

### 4.10 Gated
能力包装器。Props：`feature: FeatureKey`、`fallback?: ReactNode`、`children`。

```tsx
<Gated feature="ai_generation" fallback={<DisabledPlaceholder reason="LLM not configured" />}>
  {children}
</Gated>
```

读取 `useCapabilities()` Zustand store。在 `capability.changed` WS 事件上重渲染。若未提供 fallback 且特性被禁用，则渲染 `null`。

### 4.11 TierBadge
Topbar 芯片。Props：无（读 `useCapabilities`）。按分层呈现变体（灰/蓝/紫 —— 见 1.6 节）。点击 → Popover 展示分层信息 + Configure 链接。

### 4.12 AutonomyIndicator
小号标签，例如 "Mode: assist"。Props：无（读 `useCapabilities().autonomy`）。用于 AiPanel 头部，可选也用于 Topbar。点击 → 打开 `/settings/automation`。

### 4.13 McpProviderPill
服务商名 + 健康圆点。Props：`provider: { name, health, transport }`。变体：healthy=绿、degraded=琥珀、down=红、unchecked=灰。用于步骤编辑器、Integrations 卡、GenerateModal 第 3 步。

### 4.14 DisabledTooltip
禁用按钮/菜单项的包装器。Props：`reason: string`、`children`。悬停/聚焦时渲染 shadcn `<Tooltip>` 显示原因文本。对子元素应用 `aria-disabled="true"` + `pointer-events-none`。凡是 AI 特性被门禁关闭处一律使用。

```tsx
<DisabledTooltip reason="LLM not configured. Settings → LLM">
  <Button disabled>Generate (AI)</Button>
</DisabledTooltip>
```

### 4.15 CostChip
用量展示。Props：`tokens: number`、`cost: number`、`currency?: 'USD'`。渲染等宽的 "4.2k tokens · $0.034"。可选 `provider?` 加前缀。可选 `toolCalls?` 追加 "· 3 tool calls"。点击 → 打开明细抽屉（执行详情上下文）。

### 4.16 DisabledPlaceholder
`<Gated>` 的兜底。Props：`reason: string`、`cta?: { label, href }`。渲染弱化卡片，带锁图标 + 原因 + 可选 CTA 链接（例如 "Configure LLM" → `/settings/llm`）。

### 4.17 SplitGenerateButton

测试用例头部的"生成"主 CTA（取代原来单一的 "Generate with AI"）。shadcn `<DropdownMenu>` 挂在拆分按钮上：左半 = 默认动作，右半 = chevron 下拉。由 M1d-20..M1d-28 使用。

**Props：**

| Prop | 类型 | 说明 |
|------|------|-------|
| `defaultAction` | `'manual' \| 'openapi' \| 'recorder' \| 'crawler' \| 'ai'` | ZERO 下默认 `'manual'`，CLOUD/LOCAL 下默认 `'ai'`（能力感知）。 |
| `suiteId?` | `string` | 预填任意所开模态框中的测试集选择器。 |
| `onPickGenerator?` | `(kind) => void` | 可选覆盖；默认路由到 ModalRouter。 |

**菜单项（上 → 下）：**

| 项 | 图标 | 动作 | 何时启用 | 门禁 |
|------|------|--------|--------------|------|
| Manual | pencil | 打开 `<ManualCreateModal>` | always | none |
| Generate from OpenAPI | `{ }` | 打开 `<GenerateModal>` 第 2 步，source=`openapi`，strategy=`deterministic` 锁定 | M2+ | 落地前 `<DisabledTooltip reason="Available in M2">` |
| Record from browser | red dot | 打开浏览器录制流程（确定性） | M2+ | 落地前 `<DisabledTooltip reason="Available in M2">` |
| Crawl URL | link icon | 打开爬虫流程（启发式，确定性） | M2+ | 落地前 `<DisabledTooltip reason="Available in M2">` |
| Generate with AI | sparkle（紫） | 打开 `<GenerateModal>` 第 4 步，strategy=`ai_only` | CLOUD/LOCAL | 菜单项外层 `<Gated feature="ai_generation">`；ZERO 下显示 `<DisabledTooltip reason="LLM not configured. Settings → LLM">` |

**视觉：** 主按钮样式（`bg-accent text-accent-fg`），chevron 分隔线用 `border-accent-fg/20`。下拉内行悬停：`bg-elev-2`。AI 项带紫色星芒图标（`text-violet`）标记能力来源。

**分层行为：** 按钮本身**永不隐藏** —— 只有单个菜单项被禁用。ZERO 用户仍能看到"生成" + 3 个确定性选项（当前 M2 待实现）+ 1 个禁用的 AI 选项，因此该能力可被发现。

### 4.18 ManualCreateModal

shadcn `<Dialog>`，max-w 520px。可从 `<SplitGenerateButton>` 的 "Manual" 项以及测试用例空状态打开。

**字段：**

| 字段 | 类型 | 校验 |
|-------|------|------------|
| `name` | 文本输入 | 必填，1-200 字符 |
| `suiteId` | 测试集选择器组合框（按名称搜索） | 必填；若路由带测试集则默认为当前测试集 |
| `priority` | 选择 `P0` / `P1` / `P2` / `P3` | 默认 `P2` |
| `tags` | 标签输入（slug 芯片的 `<MultiInput>`） | 可选，最多 16 |
| `owner` | 用户选择器组合框（工作区成员 + "Unassigned"） | 默认 = 当前用户 |

**底部：** Cancel · "Create + Open editor（创建并打开编辑器）"（主按钮，`bg-accent`）。

**行为：**

- 提交 → `POST /api/v1/test-cases`，体 `{ name, suiteId, priority, tags, ownerId }` → 201 后路由 push `/cases/:id/edit`（打开 `<CaseEditor>`）。
- 乐观关闭 + 按钮 spinner；4xx/5xx 时回滚 toast。
- `Cmd/Ctrl+Enter` 提交。
- 无分层门禁 —— 手动创建兼容 ZERO。

### 4.19 CaseEditor（路由组件）

全屏编辑器，挂载于路由 `/cases/:id/edit`。组件：`src/routes/(app)/cases/$caseId/edit.tsx`。不是模态框 —— 完全替换主内容区（Sidebar + Topbar 保留）。

**头部（吸顶，56px，`border-b border-border`）：**

- 左：可编辑标题（内联，点击即改）、标签胶囊行、优先级徽标（点击 → 内联选择）。
- 中：保存状态指示 —— `<SaveStatusPill>` 显示 `Saved · 12s ago` / `Saving…`（spinner）/ `Unsaved changes`（琥珀点）/ `Conflict`（红点，见下）。
- 右："Run now" 按钮（位于右上动作工具栏；与详情视图 §3.2:282 位置一致）、溢出菜单（Duplicate、Archive、Delete）。

**页签（shadcn `<Tabs>`）：** Steps · Assertions · Requirements · Metadata。

**Steps 页签：**

- `@dnd-kit/sortable` 步骤卡列表。拖拽把手 = 左侧 6 点握柄。
- 每个步骤行对 `code` 字段使用 `<MonacoCodeEditor>` 懒挂载，Monaco 就绪前渲染 `<TextareaPlaceholder>`。
- 列表末尾的 "Add step（添加步骤）" 按钮 → POST `/test-cases/:id/steps`，随后滚动到该行并聚焦动作输入。
- 重排通过 PATCH `/test-cases/:id/steps/reorder`（批量）持久化。

**Assertions 页签：** 断言行列表（kind 选择、目标定位器、期望值）。

**Requirements 页签：** 关联的需求 ID（组合框添加，芯片移除）。调用 `PUT /test-cases/:id/requirements`。

**Metadata 页签：** 负责人、测试集、来源（只读胶囊）、`created_at`、`updated_at`、审计日志链接。

**保存行为：**

- **Cmd/Ctrl+S** 触发显式保存（PATCH `/test-cases/:id`，提交完整草稿）。成功时 toast。
- 字段失焦后 800ms 防抖自动保存（PATCH）。
- **乐观更新 + 回滚：** 以 Zustand 承载本地草稿；PATCH 失败时回滚 + `undoToast` 显示原因。
- **`If-Unmodified-Since` 请求头**，携带最近一次获取状态的 `updated_at`。遇 `409 Conflict` 时显示 toast："Someone else edited this case. [View diff] [Discard mine] [Keep mine]" —— diff 抽屉走 `/test-cases/:id/history`。
- **`useBlocker` 守卫**（TanStack Router）拦截脏状态导航：提示 "You have unsaved changes. Discard?"，选项 Cancel / Discard。

**分层行为：** 编辑器本身兼容 ZERO。按步骤的 "Translate to code" 按钮由 `<Gated feature="ai_translation">` 门禁（已存在于 § 3.2.2）。"AI: suggest edge cases" 由 `<Gated feature="ai_generation">` 门禁。

### 4.20 MonacoCodeEditor

`@monaco-editor/react` 的包装，**懒加载**以缩小首屏包体（Monaco 约 3MB）。

```tsx
const MonacoCodeEditor = React.lazy(() => import("@monaco-editor/react").then(m => ({ default: wrap(m.default) })));

<Suspense fallback={<TextareaPlaceholder value={code} onChange={onChange} rows={6} />}>
  <MonacoCodeEditor value={code} onChange={onChange} language={lang} />
</Suspense>
```

**Props：**

| Prop | 类型 | 说明 |
|------|------|-------|
| `value` | `string` | 源代码。 |
| `onChange` | `(v: string) => void` | 上游防抖。 |
| `language` | `'typescript' \| 'python' \| 'json'` | 默认 `'typescript'`。取自 `mcpProvider.language` 提示。 |
| `height` | `number \| string` | 默认 `'auto'`（clamp 96px–480px）。 |
| `readOnly?` | `boolean` | 用于历史 diff 视图。 |

**主题：** 首次挂载时注册自定义 Monaco 主题 `divine-dark` —— `editor.background: #111111`（`bg-elev-1`）、`editor.foreground: #fafafa`（`fg-1`）、`editor.lineHighlightBackground: #161616`（`bg-elev-2`）、`editorLineNumber.foreground: #525252`（`fg-5`）、选区用 accent `#4ade80`。

**选项：** `accessibilitySupport: "on"`、`minimap.enabled: false`、`scrollBeyondLastLine: false`、`fontFamily: 'Geist Mono'`、`fontSize: 12`、`tabSize: 2`。

**无分层门禁** —— 编辑器兼容 ZERO（用于手动编写代码）。

### 4.21 TextareaPlaceholder

Monaco 包解析期间在 `<Suspense>` 内渲染的最小兜底。相同 `height` 与字体（`font-mono text-[11.5px]`，行高与 Monaco 对齐）。提交行为一致（同一 `onChange` 契约）。

**Props：**

| Prop | 类型 | 说明 |
|------|------|-------|
| `value` | `string` | |
| `onChange` | `(v: string) => void` | |
| `rows?` | `number` | 默认 6。 |
| `placeholder?` | `string` | 默认 "Loading editor…"。 |

**视觉：** `bg-elev-1`、`border border-border`、`rounded-md`、`p-2`，无语法高亮。字段内右上角有小号 "Loading editor…" eyebrow（`text-[11px] text-fg-5`）。

### 4.22 Toaster

基于 Sonner 的全局 toast 层。在 TanStack Router 树的 `__root.tsx` 中挂载一次。

```tsx
<Toaster richColors closeButton position="bottom-right" />
```

**Props（透传给 sonner）：** `richColors`、`closeButton`、`position` 固定为 `bottom-right`（不要移动 —— 交互手感有锚定感）。

**Token 用法：** sonner 的主题通过 CSS 变量继承设计 token；在 `globals.css` 中覆盖：

```css
[data-sonner-toaster] {
  --normal-bg: var(--bg-elev-1);
  --normal-border: var(--border);
  --normal-text: var(--fg-1);
  --success-bg: rgba(74,222,128,.12);
  --error-bg: rgba(248,113,113,.12);
}
```

无分层门禁。

### 4.23 undoToast(label, onUndo, ttlMs=8000)

辅助函数，弹出一个带 "Undo" 按钮的 sonner toast。用于 **case、suite、project、requirement、defect** 的软删除动作。

**签名：**

```ts
undoToast(label: string, onUndo: () => Promise<void> | void, ttlMs: number = 8000): void
```

**行为：**

- 渲染 toast，正文 = `label`（例如 `"Test case TC-1045 archived"`）+ 动作按钮 "Undo"。
- 点击 "Undo" 调用 `onUndo()` 后 `toast.dismiss()`；若被拒绝，替换为错误 toast `"Undo failed: {reason}"`。
- 在 `ttlMs`（默认 8s，与 sonner 对可操作 toast 的默认值一致）时自动消失。
- 未撤销即消失后，软删除转为永久（服务端：`deleted_at` 标记保留；清理 worker 在 30d 保留期后回收 —— 见 API.md）。

**用法示例：**

```ts
async function archiveCase(id: string) {
  await api.testCases.archive(id);
  undoToast(`Test case ${id} archived`, () => api.testCases.unarchive(id));
}
```

无分层门禁。

---

## 5. 交互与动画

| 元素 | 行为 |
|---------|----------|
| 实时指示圆点 | `animation: pulse 2s infinite` |
| 执行进度 | 不确定条纹（indeterminate stripe）或 `running` 色偏琥珀 |
| 流式日志 | 新行淡入（200ms opacity 0→1）+ 自动滚到底部，除非用户已向上滚动 |
| 生成用例行 | `slideIn 0.3s ease-out`（translateY -4 → 0，opacity 0 → 1） |
| 模态框打开 | shadcn 默认（淡入 + 缩放） |
| 行悬停 | 背景切到 `var(--bg-elev-2)`，120ms ease |
| 页面切换 | 无 —— 即时导航（这是工具，不是宣传册） |
| **能力变更** | Toast "AI features {enabled\|disabled}" + `<Gated>` 消费方重渲染（Zustand）+ topbar `<TierBadge>` 更新 |
| **MCP 健康变更** | Topbar 小号**健康圆点指示器**（右上，TierBadge 旁）—— 全部健康为绿，任一降级为琥珀，任一宕机为红。点击 → 打开 `/integrations?tab=mcp`。颜色变化带过渡动画。 |
| **审批卡出现**（assist 模式） | 从 AiPanel 会话底部滑入，轻微提示音（可选，默认关闭），动作按钮上焦点捕获 |

遵循 `prefers-reduced-motion` —— 关闭 pulse 与 slide-in。

---

## 6. 空状态（必备）

| 界面 | 空状态文案 | CTA |
|--------|---------------|-----|
| 测试用例（无测试集，ZERO 分层） | "No cases yet. Generate from OpenAPI, record a browser session, or write manually." | [Generate from OpenAPI] [Record] [Write manually]（3 个按钮） |
| 测试用例（无测试集，LOCAL/CLOUD） | "No test cases yet. Want to generate from a PRD?" | "Generate with AI" |
| 测试用例（ZERO 下的 AI 页签） | 页签隐藏 —— 不适用 |
| 测试执行 | "No runs in the last 30 days. Trigger one from a test case or your CI." | "View test cases" |
| 缺陷 | "No open defects. Suite kamu lagi clean."（暂无未关闭缺陷 —— 你的测试集目前干净） | "View resolved (12)" |
| 可追溯性（ZERO） | "No requirements imported. Paste a PRD or import OpenAPI." | "Add source" |
| 可追溯性（LOCAL/CLOUD） | "No requirements imported. Connect Linear, Notion, or paste a PRD." | "Add source" |
| 集成 | （永不为空 —— 始终展示可用选项） | — |
| AI 面板 | （ZERO 下整体隐藏 —— 无需空状态；外壳布局自动重排） | — |
| Settings → LLM（ZERO） | （表单本身就是"空"/未配置状态） | 填写后 "Test connection" |

**ZERO 专用文案规则：** 凡是通常会展示 AI 能力的位置，替换为链接 "AI features unavailable — [Configure LLM]"，指向 `/settings/llm`。不要假装 AI 存在，然后在点击时才失败。

---

## 7. 实现新界面时的规则

0. **任何触及 AI 的组件先在外层包 `<Gated>`** —— 在暴露该能力之前，确保门禁已就位。否则界面在 ZERO 分层下会坏。
1. **遵守本规格** —— 上文的逐屏章节定义了视觉目标。**注意：** 规格以 CLOUD 分层为上限描述 —— ZERO 分层渲染的是**子集**；要按能力门禁做适配。
2. **匹配间距** —— 注意页面头部 18px 内边距、内容两侧 24px、卡片内边距 14px
3. **匹配文案** —— 除用户内容外，使用稿件的确切措辞
4. **检查字号** —— 除非稿件里有，否则不要升到 14px 或 16px
5. **使用设计 token** —— `bg-elev-1`、`border-subtle` 等。不要发明新的十六进制色值。
6. **补空状态** —— 无数据的界面必须仍然可用（ZERO 专用文案见第 6 节）
7. **补加载态** —— 列表用骨架行，KPI 用微光占位
8. **接上 WebSocket / SSE**（若数据实时变化：执行、智能体会话、能力事件、MCP 健康）
9. **宣布完成前必须在两个分层下手动测试该界面** —— 切换环境变量 `DIVINE_LLM_PROVIDER=none` 与 `DIVINE_LLM_PROVIDER=anthropic` 复测。ZERO 分层常被跳过，导致用户真在 ZERO 时界面是坏的。
10. 先**手动冒烟**，再为 hooks/utils 写 Vitest 单测、为快乐路径写 Playwright E2E（最好按分层各写 E2E）

---

## 8. M1e —— 本地认证、邀请与超级管理员

兼容 ZERO 分层（无 LLM，无 `<Gated>`）。鉴权纯基于角色。
共享的 `Role` 枚举：`OWNER` / `ADMIN` / `QA` / `VIEWER`。

### 8.1 `/login` —— `routes/login.tsx`

- 邮箱/密码表单为**主路径**（以 form-encoded 提交到 `POST /auth/cookie/login`）。
- "Sign in with Google" 为**次要**路径，**仅当**
  `capabilities.auth.google_oauth_enabled === true` 时渲染。该路由惰性拉取
  `/capabilities`（它位于 `_app` 守卫之外）。按钮永不硬编码为开启；
  `auth` 段缺失 ⇒ 按钮隐藏。

### 8.2 `/accept-invite` —— `routes/accept-invite.tsx`

- 公开路由。通过 `GET /invitations/validate` 校验 `?token=`；展示
  邮箱 / 工作区 / 角色 / 到期时间；收集姓名 + 密码；已过期、
  已撤销、已接受的 token 显示明确的错误状态。

### 8.3 Settings → Account —— `routes/_app/settings.tsx`（路径 `/settings`）

- 页签：**Account**（默认）+ **Members**（仅 ADMIN/OWNER）。
- Account：修改密码表单（当前 + 新 + 确认，最少 8 字符）→
  `PATCH /users/me/password`。处理 400 当前密码错误；成功后
  重新拉取 `["auth","me"]`，使 `must_change_password` 清除。
- **must_change_password 守卫**：在 `routes/_app.tsx` 的 `beforeLoad` 中强制
  （而非组件 effect —— 避免渲染闪烁 + 重定向循环）。当该
  标记置位且用户不在 `/settings` 时，`redirect` 到
  `/settings?force_password=1`。页面显示琥珀色横幅
  （"You must change your password before continuing"）。

### 8.4 Settings → Members —— `components/settings/MembersPanel.tsx`

- 成员表（`GET /workspaces/:id/members`）。
- **Invite** 按钮（ADMIN+）→ 模态框（邮箱 + 角色；可选 ADMIN/QA/VIEWER ——
  绝不含 OWNER）→ `POST /workspaces/:id/invitations`。返回的一次性链接
  带复制到剪贴板按钮（`CopyButton`）渲染。
- 待处理邀请表，状态为派生计算（pending / accepted / revoked /
  expired，客户端由 `accepted_at` / `revoked_at` /
  `expires_at` 计算）+ **Revoke** + **Resend**。Resend 展示新的可复制链接。
  所有变更都会失效邀请查询缓存（TanStack Query）。

### 8.5 Admin → Users —— `routes/_app/admin.tsx`（路径 `/admin`）

- 仅当 `is_superuser` 时可见：侧边栏 **Admin** 项只对
  超级用户出现，且该路由的 `beforeLoad` 把非超级用户重定向到
  `/dashboard`。
- 用户表（工作区成员 —— M1e 无全局用户列表端点）。按
  用户 **Reset password** → `POST /admin/users/:id/reset-password` → 对话框
  显示一次性 `temporaryPassword`（复制按钮 + "will not be shown
  again" 警告）。
- 重置请求复核（`GET /admin/password-reset-requests`）。当返回
  `503 ENCRYPTION_NOT_CONFIGURED` 时，该分区显示空状态
  "Encryption not configured — reset links unavailable"。

### 8.6 共享 / 接线

- `components/shared/CopyButton.tsx` —— 复制到剪贴板，带瞬时勾选
  状态；用于邀请链接、重置链接与临时密码。
- 侧边栏：**Settings** 导航项 + 底部齿轮现在链接到 `/settings`
  （此前是禁用的占位）。**Admin** 项仅对超级用户显示。
- API 客户端（`lib/api-client.ts`）：`changeOwnPassword`、`createInvitation`、
  `listInvitations`、`revokeInvitation`、`resendInvitation`、`listMembers`、
  `adminResetPassword`、`listPasswordResetRequests`、`invitationStatus`。
- OAuth 可用性来源：`stores/use-capabilities.ts`
  `Capabilities.auth.google_oauth_enabled`。

> 注意：`Capabilities.auth` 与 `MeResponse.must_change_password` /
> `is_superuser` 是已文档化、但尚未出现在已提交的
> `openapi.json` 中的契约字段；前端将其视为可选并安全降级
> （OAuth 按钮隐藏、不强制改密、Admin 导航隐藏），直到
> 后端真正输出它们。

| 0.3 | 2026-05-31 | M1e local auth: login OAuth-conditional, accept-invite, Settings→Account/Members, Admin→Users |
