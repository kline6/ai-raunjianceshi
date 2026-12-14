# CLAUDE.md — Divine 编码规则

> 本仓库中每个 AI 编码代理（Claude Code、Cursor、Cline 等）都必须遵守的约束上下文。写代码**之前**先读它。
>
> Divine = **Python/FastAPI 后端** + **Vite/React 前端** + **MCP 原生插件层** + **工作区 LLM 就绪状态**。

---

## 1. Divine 是什么

**MCP 原生测试平台。手动 TCM、确定性执行，配置好之后可自主运行 AI。你的技术栈、你的 LLM、你的数据。**

一个可自托管的开源平台，组合了以下能力：

- **手动 TCM** —— 传统测试用例编辑器（步骤、预期、断言、可追溯性）
- **确定性执行器** —— 通过可插拔的 MCP 服务器执行步骤（Playwright、API HTTP、Postgres、GraphQL、gRPC、Mongo、Kubernetes、自定义）
- **AI 生成（可选）** —— 用户自带 LLM 密钥时，代理可从 PRD / OpenAPI / URL / MCP 发现结果生成用例
- **AI 诊断（可选）** —— 有可用 LLM 时自动归类缺陷（FLAKE / REGRESSION / ENVIRONMENT / TEST_BUG）
- **LLM 辅助执行** —— 工作区 LLM 保存并通过校验之后，MCP、执行与 AI 能力才解锁

定位：TestRail + Playwright 的自托管替代方案，自带（BYO）LLM，不绑定任何模型服务商。

视觉参考：[`docs/UI_SPEC.md`](./docs/UI_SPEC.md)。

---

## 2. 工作规则

### 2.1 永远先做这一步

**`docs/ROADMAP.md` 是唯一入口。** 要继续做任何功能，都从那里开始 —— 在当前里程碑中挑下一条尚未勾选 `[x]` 的验收标准。顺序与范围由 ROADMAP 决定；不要凭记忆行事，也不要先看别的文档。

其他规格文档都是**条件引用**，只在你手上这条 ROADMAP 条目需要其细节时才打开：

| 打开这份文档 | 仅当 ROADMAP 条目… |
|--------------|---------------------------|
| `docs/PRODUCT.md` | 需要功能行为/角色画像背景时 |
| `docs/UI_SPEC.md` | 涉及前端时（组件已在其中规定） |
| `docs/API.md` | 新增/变更端点时 |
| `docs/DATA_MODEL.md` | 涉及数据库 schema 时 —— 没有规格更新 + Alembic 迁移，不要自创字段 |
| `docs/CAPABILITY_TIERS.md` | 依赖 LLM 时 —— 你必须清楚层级门禁 |
| `docs/MCP_PLUGINS.md` | 涉及执行器 / MCP 路由时 |
| `docs/AUTONOMY.md` | 属于带副作用的有自主度动作时 |

每份文档顶部都有一条构建状态横幅（已构建 vs M2–M4 规格）—— 信任内容之前先读它。若 ROADMAP 与某份规格冲突，**以 ROADMAP 为准**；并在同一个 PR 里更新该规格。

### 2.2 禁止事项

- 不要在未更新 `docs/ARCHITECTURE.md` 的情况下新增依赖
- 不要创建持久化的「演示数据」—— 一律用 Python seed 脚本
- 不要硬编码凭证、API 密钥或生产环境 URL —— 用环境变量
- 不要写 barrel 文件（`__init__.py` 全量再导出 / `index.ts` 再导出）—— 直接 import
- 不要在 Python 里用 `Any`（mypy 严格模式）—— 用具体类型、`TypedDict` 或 `Protocol`
- 不要在 TypeScript 里用 `as any` —— 用类型收窄 / `unknown` + Zod 校验器
- 不要在 API 路由里直接调用 LLM SDK —— 一律经 LiteLLM 走 `packages/agent`
- 不要在 API 路由里直接调用 MCP 服务器 —— 一律走 `packages/mcp/client`
- 不要跳过 MCP、执行或 AI 功能的 **LLM 就绪状态门禁**
- 不要以明文保存任何密钥 —— 一律经 `packages/core/crypto` 使用 AES-GCM
- 不要跳过变更操作的审计日志 —— 每个写操作都通过 `audit_log` 表记录

### 2.3 必须事项

- **Python 3.12** 且带类型标注（mypy 严格模式，`disallow_untyped_defs = true`）
- 所有 API 输入/输出 + DTO 使用 **Pydantic v2** schema
- 所有数据库访问使用 **SQLAlchemy 2 async** + **Alembic**（除性能关键路径外不用裸 SQL，且需加 `# perf: raw SQL` 注释）
- **FastAPI** + 依赖注入（不用全局变量；每个服务都通过 `Depends` 注入）
- 配置 **Ruff** + **Black** + isort（统一用一个工具：ruff format）
- 测试用 **pytest async**（`pytest-asyncio` 严格模式）
- **前端 TypeScript 严格**模式；客户端用 Zod schema 校验 API 输入输出
- 所有 **AI 调用**都经 `packages/agent`（LiteLLM 路由）
- 所有 **MCP 调用**都经 `packages/mcp/client`（注册表 + 连接池）
- 所有 **数据库访问**都走 repository 模式（`packages/db/repositories/*.py`）
- 存储的密钥使用 **AES-GCM**，经 `packages/core/crypto`
- 每个变更操作都写**审计日志**（`packages/db/audit.py`）
- 每个依赖 LLM 的端点（代理生成、诊断、翻译、提示词）都必须强制 `require_llm_ready` 或 `ensure_llm_ready`；确定性测试执行与标准 MCP 操作在没有 LLM 时仍然可用
- 每个依赖 LLM 的 UI 功能都必须包在 `<Gated feature="...">` 中

---

## 3. 代码规范

### 3.1 命名

- Python 文件：`snake_case.py`
- TS 模块文件：`kebab-case.ts`
- React 组件：`PascalCase.tsx`
- 数据库表：`snake_case`，复数（`test_cases`、`test_runs`、`mcp_providers`）
- API 路由：`kebab-case` 复数（`/api/v1/test-cases`、`/api/v1/mcp/providers`）
- 环境变量：`SCREAMING_SNAKE_CASE`，前缀 `DIVINE_*`（例如 `DIVINE_DATABASE_URL`、`DIVINE_REDIS_URL`）。LLM **不**通过环境变量配置 —— 它在 Web 界面上按工作区逐个配置。
- Python 类：`PascalCase`
- Python 函数/变量：`snake_case`
- 常量：`UPPER_SNAKE_CASE`

### 3.2 目录约定

**后端（Python）：**

```
apps/api/src/
├── main.py              ← FastAPI app factory
├── routers/             ← thin route handlers, call services
│   ├── test_cases.py
│   ├── runs.py
│   ├── mcp.py
│   ├── capabilities.py
│   └── ...
├── services/            ← business logic, transactional
│   ├── test_case_service.py
│   ├── run_service.py
│   └── ...
├── deps/                ← dependency injection providers
│   ├── auth.py          ← current_user, require_role
│   ├── tier.py          ← require_llm_ready, require_autonomy (legacy filename)
│   └── db.py            ← session provider
└── schemas/             ← Pydantic v2 request/response DTOs

apps/runner/src/
├── worker.py            ← ARQ entrypoint
├── jobs/                ← per-job handler (run_test_case, etc)
└── executors/           ← MCP step dispatcher

packages/agent/divine_agent/
├── providers/           ← LiteLLM wrapper + mock
├── graphs/              ← LangGraph state machines per mode
├── prompts/             ← versioned prompt files
└── tools/               ← agent tool registry

packages/mcp/divine_mcp/
├── client.py            ← MCP client abstraction
├── registry.py          ← provider lookup
├── pool.py              ← connection pooling
└── bundled/             ← bundled provider configs

packages/db/divine_db/
├── models/              ← SQLAlchemy declarative
├── repositories/        ← repo pattern
├── migrations/          ← Alembic versions
└── audit.py             ← audit log helper

packages/shared/divine_shared/
└── schemas/             ← cross-package Pydantic types

packages/core/divine_core/
├── capabilities.py      ← LLM readiness feature flags
├── autonomy.py          ← autonomy resolver
└── crypto.py            ← AES-GCM helper
```

**前端（Vite + React 19）：**

```
apps/web/src/
├── routes/              ← TanStack Router file-based routes
│   ├── __root.tsx
│   ├── dashboard.tsx
│   ├── cases/index.tsx
│   ├── cases/$caseId.tsx
│   ├── runs/$runId.tsx
│   └── ...
├── components/
│   ├── ui/              ← shadcn primitives
│   ├── shell/           ← Sidebar, Topbar, AiPanel
│   ├── gating/          ← <Gated /> wrapper
│   ├── dashboard/
│   ├── cases/
│   ├── runs/
│   ├── mcp/             ← MCP provider browser
│   └── shared/
├── lib/
│   ├── api-client.ts    ← typed fetch (generated from OpenAPI)
│   ├── ws-client.ts     ← native WebSocket wrapper
│   └── utils.ts         ← cn(), formatters
├── stores/              ← Zustand (capabilities, ui-state, auth)
│   ├── use-capabilities.ts
│   └── use-autonomy.ts
└── styles/
    └── globals.css      ← Tailwind 4 + tokens
```

### 3.3 设计令牌（Tailwind）

令牌定义在 `apps/web/tailwind.config.ts` 中。**不要发明新颜色。**

| 令牌 | 值 | 用途 |
|-------|-------|-------------|
| `bg-base` | `#0a0a0a` | 页面背景 |
| `bg-elev-1` | `#111` | 卡片表面 |
| `bg-elev-2` | `#161616` | 悬停 / 嵌套 |
| `border` | `#262626` | 默认边框 |
| `fg-1` | `#fafafa` | 主要文字 |
| `fg-3` | `#a3a3a3` | 次要文字 |
| `fg-4` | `#737373` | 三级 / 弱化文字 |
| `accent` | `#4ade80` | 主要操作、通过状态 |
| `red` | `#f87171` | 失败、严重 |
| `amber` | `#fbbf24` | 警告、不稳定用例 |
| `violet` | `#a78bfa` | AI 生成、与代理相关 |

字体：UI 用 **Geist Sans**，代码/ID/数字用 **Geist Mono**。

### 3.4 Copy / language

- 产品界面：**默认中文**（浏览器语言是 `zh*` 时走中文，否则回退英文）。文案放在 i18next 词典 `apps/web/src/locales/{zh,en}.json` 里，组件内不允许硬编码任何语言的字符串。
- 错误提示：面向用户可读的中文；日志、异常堆栈、以及给开发者看的原始报错保持英文原文。
- 文档与注释：**默认中文**。`docs/**`、`README.md`、`CONTRIBUTING.md`、以及代码注释、docstring 一律中文书写；标识符、命令、路径、配置键、报错原文保持英文，不做翻译。
- 给 AI 编码代理的会话回复：跟随用户语言；代码、ID、技术术语保持英文。

---

## 4. LLM 就绪状态规则

Divine 没有按模型服务商划分的能力层级。本地模型与托管模型遵循同一套按工作区生效的生命周期（见 [CAPABILITY_TIERS.md](./docs/CAPABILITY_TIERS.md)）：

- `not_configured` —— 只有手动 Web TCM、确定性执行、认证、工作区管理和 LLM 设置可用
- `validation_required` —— 配置已保存或已变更，但尚未通过连接测试
- `ready` —— AI 生成、代理化执行、自愈合以及各 LLM 功能已启用

唯一事实来源是当前生效的加密 `LLMConfig` 及其持久化的 `last_validated_at`。启动过程不得仅仅为了探测就绪状态就消耗一次补全调用。

### 强制规则

- 每个依赖 LLM 的端点都声明其就绪状态要求：
  ```python
  @router.post("/agent/generate", dependencies=[Depends(require_llm_ready)])
  async def generate(..., ctx: TenantContext, session: AsyncSession):
      ...
  ```
- 每个依赖 LLM 的 UI 功能都包在 `<Gated>` 中：
  ```tsx
  <Gated feature="ai_generation" fallback={<UpgradeHint />}>
    <GenerateModal />
  </Gated>
  ```
- **永远不要假定 LLM 可用** —— 手动 Web 工作流、确定性执行与内置 MCP 工具在没有 LLM 时也必须可用。
- 只有依赖 LLM 的工作流（采样、代理化翻译、AI 缺陷描述、提示词实验）需要预先校验过的工作区 LLM。
- 确定性测试执行（Playwright、HTTP、Postgres、Slint）在没有活跃 LLM 时也能运行。
- 代理化步骤（带不可逆副作用）需要自主度门禁：`require_autonomy(AutonomyLevel.ASSIST)`
- 先测无 LLM 的手动行为，再测校验过的托管与本地服务商。
- MCP 客户端只包含 `DIVINE_API_URL` 与 `DIVINE_API_KEY`；服务商的密钥留在服务端。
- 禁止 MCP 采样。模型相关工作一律走 `/api/v1/llm/complete`。

---

## 5. MCP 规则

MCP 是主要插件层。见 [MCP_PLUGINS.md](./docs/MCP_PLUGINS.md)。

### 强制规则

- 永远不要把 API 路由当作调用 MCP 服务器的直接入口 —— 一律走 `packages/mcp/client`
- 每个 `Step` 都声明 `mcp_provider`（TEXT）+ `target_kind`（ENUM）；若为空，默认路由来自 `target_kind` 映射
- 新增内置 MCP 时，要更新：
  1. `packages/mcp/src/divine_mcp/bundled/<name>.py` —— 实现 `BundledServer` 协议，并在模块级调用 `register_bundled_builder`
  2. `bundled/in_process_runtime.py` —— 把名字加进 `_LAZY_MODULES`，否则运行时找不到它
  3. `packages/mcp/src/divine_mcp/providers/builtin_specs.py` —— 规格（`transport=IN_PROCESS`、工具目录）。这里的目录就是契约；有一个 provider 测试会断言通告的工具与其一致
  4. `packages/mcp/src/divine_mcp/routing.py` —— 默认路由，前提是它应成为某个 `target_kind` 的默认值
  5. `docs/MCP_PLUGINS.md`（清单 + 注意事项）和 `docs/DEPLOYMENT.md`（打包）

  除此之外不要动别的。步骤可以指名任何内置项，因为 `BUNDLED_MCP_PROVIDERS` 派生自 `BUILTIN_SPECS` —— 它曾经是一份在 `run_service` 里重复的硬编码列表，两者漂移后，一个真实服务商被误判为未注册而拒绝。不要再引入手工维护的副本。

### 桌面端目标

`slint-mcp` 是内置的，且**在进程内运行**，这与 `computer-use-mcp`、`electron-mcp` 不同 —— 后两者仍是外部 stdio 二进制，由 `command_pin` 解析。Slint 1.17 在被测应用内部嵌入了一个 MCP 服务器，因此没有需要安装的二进制：该服务商自己接管应用进程，并把 Divine 的 `slint.*` 契约桥接到应用自身的工具上。应用必须以 `--features slint/mcp` 构建，并以 `SLINT_EMIT_DEBUG_INFO=1` 运行。

选择器语法依次是 id、无障碍标签、`index` —— Slint 的 id 是组件作用域的，所以一个 id 会命中该组件的每个实例。元素解析会轮询直到目标出现（`timeout_s`，默认 15s）：UI 是在改变它的那次调用之后才稳定下来的，只瞄一眼就是竞态。

### 本地运行平台

`make dev` 假定 docker-compose 栈在跑。没有它时，`.env` 里两个设置会指向解析不出来的主机名，而失败表象看起来跟原因毫无关系：

- `DIVINE_REDIS_URL=redis://redis:6379` —— 执行器启动即退出。改为 `redis://127.0.0.1:6379/0`。
- 产物默认走 S3/MinIO —— 步骤上传会在步骤**已通过之后**失败，于是执行卡在 RUNNING。设置 `DIVINE_ARTIFACTS_BACKEND=local` 与 `DIVINE_ARTIFACTS_DIR=<abs path>`。

否则这两件事会白白耗掉你一个下午：

- **执行器不热重载。** 动过内置服务商后要重启它。陈旧的执行器会报**上一次**的错误文本，读起来像真实测试失败，而不是进程过期。
- **一次执行只用一个 MCP 会话跑完它的所有用例。** 共享外部状态（工作目录、数据库）的用例会按选择顺序互相串味。给每个用例各自一份。 （临时执行单个用例时曾经会跑**整个项目** —— 执行器忽略了持久化的选择。已修；修复之前创建的执行仍会回退为项目级。）
- 用户提供的 MCP 命令是**不可信的** —— 按 [MCP_PLUGINS.md § security](./docs/MCP_PLUGINS.md) 做沙箱隔离：
  - 在受限能力的容器中运行
  - 除非显式挂载，否则不可访问宿主机文件系统
  - 通过 NetworkPolicy 做出口白名单
  - 强制超时（每次工具调用默认 30s）
- 来自 MCP 的步骤输出必须先经 `packages/mcp/normalizer.py` 规范化，才能存储/流式推送

---

## 6. Git 工作流

- 每个功能一个分支：`feat/<scope>-<short-desc>`（例如 `feat/agent-prd-parser`）
- 提交信息：**约定式提交** —— `feat(agent): add PRD parser` / `fix(api): handle 429 from anthropic`
- PR 标题沿用同样的提交信息风格
- 每个 PR 都必须：通过 lint、mypy、typecheck、pytest、vitest，并写明里程碑（`Closes #M2-3`）
- 压缩合并（squash merge）到 `main`（一条验收标准 = main 上的一个提交）
- 合并前等 CI 绿 + 1 个评审

---

## 7. AI 代理拿不准的时候

如果某件事文档里没写、你拿不准：

1. 先**查 `docs/UI_SPEC.md`**，找视觉 / 行为线索
2. 实现依赖 LLM 的功能之前，**查 `CAPABILITY_TIERS.md`** —— 确认就绪门禁是清楚的
3. 若仍然含糊 → 继续之前**把问题写进 PR 描述**
4. **永远不要猜字段名、端点或 prompt 键** —— 去问清楚

---

## 8. Vibe coding 经验法则

- **手动工作流优先。** Web TCM 必须在没有 LLM 时可用；MCP 与执行在校验通过前保持失败关闭（fail closed）。
- **后端优先，前端随后。** Pydantic schema + Alembic 迁移 + 服务层测试 → 再去接 UI。
- **LLM 打桩放到最后。** 做代理功能时，先针对 `packages/agent/providers/mock.py` 以确定性方式构建，之后再接真实服务商。
- **对着 UI_SPEC 看，按就绪状态做适配。** 在工作区 LLM 就绪之前，隐藏或停用可执行控件。
- **小 PR 才赢。** 一个 PR = ROADMAP 上的一条验收标准。
- **始终吃自己的狗粮。** M3 完成后，用 Divine 跑 Divine 自己的冒烟测试集。Divine 测 Divine。
- **能力门禁不可谈判。** 没有门禁的 LLM 功能 = PR 自动阻塞。

---

## 9. 术语表

| 术语 | 含义 |
|------|------|
| **TCM** | Test Case Management（测试用例管理） |
| **MCP** | Model Context Protocol —— Anthropic 主导的代理工具层标准 |
| **Run**（执行） | 一个或多个测试用例的一次执行 |
| **Suite**（测试集） | 测试用例的逻辑分组 |
| **Gating**（门禁） | 失败即阻塞发布的执行 |
| **Flaky**（不稳定用例） | 代码没变、却在通过与失败之间来回跳的用例 |
| **Traceability**（可追溯性） | 需求 ↔ 测试用例 ↔ 缺陷之间的关联 |
| **Defect**（缺陷） | 由测试失败创建的缺陷记录 |
| **Artifact**（产物） | 一次执行的输出（截图、HAR、日志、录屏） |
| **LLM 就绪状态** | 工作区状态：`not_configured` / `validation_required` / `ready` |
| **Autonomy**（自主度） | 按工作区设置的旋钮：`manual` / `assist` / `semi_auto` / `auto` |
| **target_kind** | 枚举：`BE_REST` / `BE_GRAPHQL` / `BE_GRPC` / `FE_WEB` / `FE_MOBILE` / `FE_DESKTOP` / `DATA` / `INFRA` / `CUSTOM` |
| **mcp_provider** | 指向 MCP 服务器注册表的外键（例如 `playwright-mcp`、`api-http-mcp`） |
| **Generator**（生成器） | 创建测试用例的机制。确定性（OpenAPI、Recorder、Crawler）或 LLM 驱动（PRD、语义 URL、MCP 发现） |
| **Capability resolver**（能力解析器） | `packages/core/capabilities.py` —— 从持久化的 LLM 就绪状态推导功能开关 |
| **Mixed-MCP test**（混合 MCP 测试） | 单个测试用例内的步骤使用不同的 `mcp_provider`（例如 seed pg → 调 api → 驱动浏览器） |
| **BYO LLM** | “Bring Your Own LLM” —— 用户自备 API 密钥（云端），或在本地跑一个（Ollama） |
| **LiteLLM** | 用一个客户端接口统一路由 100+ 服务商的库 |
| **LangGraph** | 用于代理编排的状态机库 |
| **assistant-ui** | 供 AI 聊天面板使用的 React 组件库 |
