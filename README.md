# Divine —— 人人都用得起的测试平台

> **Divine Cloud 协作版即将推出。** 当前产品是完全免费的自托管平台。任何受支持的大模型服务商，解锁的功能完全一致。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/logo-dark.svg">
    <img src="assets/brand/logo-light.svg" alt="Divine" width="380">
  </picture>
</p>

<p align="center">
  <strong>管理测试用例，自动跑起来，用 AI 做分析。<br>数据留在你自己手里 —— 没有订阅费。</strong>
</p>

<p align="center">
  <a href="https://github.com/kline/divine/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/kline/divine/ci.yml?branch=main&style=for-the-badge" alt="CI 状态"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-Apache--2.0-4ade80.svg?style=for-the-badge" alt="Apache-2.0 许可证"></a>
  <a href="https://modelcontextprotocol.io"><img src="https://img.shields.io/badge/MCP-native-4ade80?style=for-the-badge" alt="MCP 原生"></a>
</p>

<p align="center">
  <a href="https://www.npmjs.com/package/@kline/divine"><img src="https://img.shields.io/npm/v/%40kline%2Fdivine?style=for-the-badge&label=launcher&color=4ade80" alt="npm 上的 @kline/divine"></a>
  <a href="https://www.npmjs.com/package/@kline/divine-mcp"><img src="https://img.shields.io/npm/v/%40kline%2Fdivine-mcp?style=for-the-badge&label=mcp&color=4ade80" alt="npm 上的 @kline/divine-mcp"></a>
  <a href="https://www.npmjs.com/package/@kline/divine-sdk"><img src="https://img.shields.io/npm/v/%40kline%2Fdivine-sdk?style=for-the-badge&label=sdk%20(ts)&color=4ade80" alt="npm 上的 @kline/divine-sdk"></a>
  <a href="https://pypi.org/project/kline-divine-sdk/"><img src="https://img.shields.io/pypi/v/kline-divine-sdk?style=for-the-badge&label=sdk%20(py)&color=4ade80" alt="PyPI 上的 kline-divine-sdk"></a>
</p>

<p align="center">
  <img src="assets/brand/readme-hero.png" alt="Divine —— 在一个地方同时测浏览器、API 和数据库的测试平台。" width="960">
</p>

---

## Divine 是什么？

**Divine** 是一个免费、可自托管的软件测试平台。

**说白了：** 你有一个网站或者 App，你想确认它的功能都是好的 —— 按钮点得动、表单填得上、数据存得对。过去你要用表格记测试用例，再一条条手动点。**Divine 用一个应用把这些全换掉。**

### Divine 能做什么？

| 你的需求 | Divine 的做法 |
|---------------|-----------------|
| 📝 把测试用例集中管理 | ✅ **测试用例管理** —— 创建、编辑、组织用例与测试集 |
| 🤖 自动跑测试 | ✅ **自动执行器** —— 自动测浏览器、API、数据库 |
| 📸 留下截图和录像 | ✅ **证据留存** —— 每次执行都产出截图和视频 |
| 🐛 跟踪失败产生的缺陷 | ✅ **缺陷跟踪** —— 用例失败时自动记录缺陷 |
| 📊 看测试报告 | ✅ **仪表盘与统计** —— 通过率、覆盖率、发布就绪度一眼可见 |
| 🔗 把需求 ↔ 用例 ↔ 缺陷串起来 | ✅ **可追溯性** —— 每条用例都能连到需求与缺陷 |
| 🔌 接入 CI/CD | ✅ **Webhook** —— GitHub、GitLab、Jira、Slack |
| 🤖 用 AI 生成测试 | ✅ **AI（可选）** —— 从 PRD 生成用例、自动诊断 |

### 谁在用 Divine？

| 角色 | 关心的事 | Divine 怎么帮 |
|---------|-------|-------------------|
| 👩‍💻 **测试工程师** | 管理用例、自动执行、跟踪缺陷 | 用例管理、MCP 执行器、证据、缺陷 |
| 👨‍💻 **开发工程师** | 确认 PR 可以安全合并、跨层级测试 | CI 流程与混合目标测试 |
| 📋 **产品经理** | 上线前看清发布就绪度 | 就绪度、统计、可追溯性 |
| 🏦 **IT / 基础设施** | 为合规要求自托管 | 自带基础设施、模型和数据 |
| 🚀 **创业团队 / 独立开发者** | 不想付订阅费、不想被厂商绑定 | 免费自托管 + 自带 LLM |

---

## 为什么选 Divine？

### 对比 TestRail / Zephyr
TestRail 收费（约 30 美元/人/月），而且没有自动执行器。**Divine 把用例管理、自动执行器、MCP 插件合在一个免费的自托管平台里。**

### 对比单独用 Playwright
Playwright 只能测浏览器。**Divine 把 Playwright 当成众多插件之一**，再加上用例管理层、可追溯性和多目标能力（不只是浏览器）。

---

## 三步上手

### ⚡ 第一步：安装（1 分钟）

**需要什么：**
- [Node.js](https://nodejs.org/) 18 或更高版本（从 nodejs.org 下载）
- [uv](https://docs.astral.sh/uv/) —— Python 包管理器（安装：`pip install uv`）

**先确认装好了：**

打开终端（命令提示符 / PowerShell / Terminal），输入：

```bash
node --version    # 必须是 v18 或更高
uv --version      # 必须能输出版本号
```

**安装 Divine：**

```bash
npx @kline/divine onboard
```

> 💡 **`npx` 是什么？** 它是 Node.js 自带的功能，不用手动安装就能运行程序。`npx @kline/divine onboard` 会自动下载并运行 Divine。

### ⚡ 第二步：打开控制台（30 秒）

安装完成后，Divine 会给你一个网址（通常是 `http://localhost:4000`），用浏览器打开即可。

**首次登录：**
- 邮箱：安装时填的那个
- 密码：安装时填的那个

> 💡 **提示：** 忘记密码就在终端执行 `divine settings` 重新生成 API Key。

### ⚡ 第三步：创建第一条测试用例

1. **登录**控制台
2. 点 **“+ 新建项目”** → 起个名字
3. 点 **“+ 新建测试集”** → 起个名字（用例的集合）
4. 点 **“+ 新建用例”** → 创建第一条用例
5. 添加**步骤** —— 每一步是一个动作（点按钮、填表单等）
6. 打开 **设置 → LLM**，保存一个服务商，点 **测试连接**
7. 点 **“执行”** → 测试会自动跑起来

> 💡 **第一次用？** 执行 `make demo` 之后打开[交互式演示](http://localhost:3000)，里面预置了可以直接跑的用例。

---

## 安装方式（详细）

### 1. 🏠 本地安装 —— 一条命令（新手推荐）

```bash
npx @kline/divine onboard
```

**这条命令做了什么：**

下载并安装所有必需组件。

**装完之后的管理命令：**

| 想做什么 | 命令 |
|------------|---------|
| 启动 Divine | `divine up` |
| 停止 Divine | `divine down` |
| 生成/刷新 API Key | `divine settings` |
| 换端口 | `divine onboard --port 5000` |

### 2. 🌐 只装 MCP 服务（不装平台）

如果你只需要给 IDE（Claude Code、Cursor、Codex）用的 MCP 服务：

```bash
npx -y @kline/divine-mcp
```

> 💡 **MCP 是什么？** MCP（Model Context Protocol）是一个标准，让 AI 智能体（比如 Claude Code）能够执行测试。接上 MCP 服务后，你可以直接从代码仓库里生成测试。

**Claude Code / Cursor 配置示例（`.mcp.json`）：**

```json
{
  "mcpServers": {
    "divine": {
      "command": "npx",
      "args": ["-y", "@kline/divine-mcp"],
      "env": {
        "DIVINE_API_URL": "http://localhost:4000",
        "DIVINE_API_KEY": "sk_divine_..."
      }
    }
  }
}
```

> 💡 **`DIVINE_API_URL` 和 `DIVINE_API_KEY` 是必填项。** MCP 启动时会校验这个 Key；工作区的 LLM 在设置里完成验证之前，MCP 会一直停在校验环节。服务商的密钥始终留在 Divine 服务端。

### 3. 🐳 完整平台 —— Docker Compose

想跑全部组件（API、前端、执行器、数据库、Redis、MinIO）：

```bash
git clone https://github.com/kline/divine && cd divine
cp .env.example .env
```

**编辑 `.env`** —— 设置超级管理员：

```bash
DIVINE_AUTH_SECRET=<32 位随机十六进制>     # 生成：openssl rand -hex 32
DIVINE_SUPERADMIN_EMAIL=admin@example.com
DIVINE_SUPERADMIN_PASSWORD=<强密码>
```

**启动：**

```bash
make docker-up            # 拉镜像并启动整栈
open http://localhost:3000
```

> 💡 **Docker Compose 是什么？** Docker 把应用跑在“容器”（隔离环境）里，Compose 让你一次同时跑多个容器。没装 Docker 就去 [docker.com](https://docker.com) 装。

### 4. ☸️ Kubernetes —— Helm

部署到 Kubernetes 集群：

```bash
helm install divine infra/helm/divine -f infra/helm/divine/values.yaml
```

> 💡 **前提：** Kubernetes 集群 + Helm + 作为外部服务的 PostgreSQL / Redis / 对象存储。

### 5. 🔧 本地开发（给贡献者）

想参与开发 Divine：

```bash
# 需要：Python 3.12 + uv，Node 20 + pnpm，PostgreSQL / Redis / MinIO
make setup     # 复制 .env → 装依赖 → 跑迁移 → 灌种子数据
make dev       # 同时启动 API（:4000）+ 前端（:3000）+ 执行器
```

**其他常用命令：**

| 命令 | 作用 |
|---------|--------------|
| `make dev-api` | 只启动 API |
| `make dev-web` | 只启动前端 |
| `make dev-runner` | 只启动执行器 |
| `make migrate` | 执行数据库迁移 |
| `make seed` | 灌入演示数据 |
| `make ci` | Lint + 类型检查 + 测试（与 CI 一致） |
| `make help` | 查看全部命令 |

---

## 只有一个 Divine 产品

Divine 是一个免费、自托管的产品。登录、工作区管理、LLM 设置、
手工测试用例管理，在接入 LLM 之前就能用。

MCP 执行、测试运行和 AI 功能，要在管理员于 **设置 → LLM** 中保存并
验证工作区 LLM 之后才会开启。Ollama、llama.cpp、vLLM、LM
Studio、Anthropic、OpenAI、Gemini、Groq、OpenRouter，以及任何自定义的
OpenAI 兼容端点，解锁的是同一套产品功能。

Divine Cloud 是未来的托管协作服务，目前**即将推出**，
和你接入的模型服务商是两件事。

---

## 你的第一次测试

从全新安装开始，你可以完整跑通一次真实的浏览器测试：

1. **登录**，创建项目、测试集和一条手工用例。
2. 打开 **设置 → LLM**，保存一个服务商，执行 **测试连接**。
3. 添加可执行步骤，目标指向 MCP 服务商，例如 `playwright-mcp`。
4. **点“执行”** —— 执行器会通过 MCP 逐步执行。
5. 在执行详情页查看实时状态、证据和缺陷。

> 💡 **整条链路都有真实的 Playwright 测试兜底** —— `make e2e-real`

---

## 接入你的 LLM

LLM 是**按工作区在 Web 界面里配置**的 —— `设置 → LLM` —— 不走环境变量文件。

**如何启用：**
1. 进入 **设置 → LLM**
2. 选择服务商（Anthropic、OpenAI、Gemini、Groq、Ollama 等）
3. 填入 API Key（AES-GCM 加密存储，此后不再回显）
4. 点 **测试连接**；验证通过后 MCP、执行和 AI 功能才会开启

**支持的服务商：**

| 类型 | 服务商 |
|---------------|-----------|
| **托管 API** | Anthropic、OpenAI、Gemini、Groq、OpenRouter、DeepSeek 等（经 LiteLLM 支持 100+ 家） |
| **自托管模型** | Ollama、llama.cpp、vLLM、LM Studio |
| **自定义** | 任何 OpenAI 兼容地址（网关、路由、代理） |

> 在工作区显式配置服务商之前，不会发生任何 LLM 调用。

---

## 仓库结构

```
divine/
├── README.md                ← 你正在看
├── CLAUDE.md                ← 给 AI 编码代理的规则
├── Makefile                 ← 全部开发命令（make help）
│
├── apps/
│   ├── web/                 ← 前端（Vite + React 19）
│   ├── api/                 ← 后端（FastAPI Python）
│   └── runner/              ← 通过 MCP 跑测试的 worker
│
├── packages/
│   ├── agent/               ← AI 智能体（LiteLLM + LangGraph）
│   ├── db/                  ← 数据库（SQLAlchemy + Alembic）
│   ├── mcp/                 ← MCP 客户端 + 注册表 + 内置服务商
│   ├── lifecycle/           ← MCP 服务：分析→生成→执行→发布
│   ├── mcp-npx/             ← @kline/divine-mcp（npm 启动器）
│   ├── divine-npx/          ← @kline/divine（一条命令启动器）
│   ├── shared/              ← 共享 Pydantic schema
│   └── core/                ← 能力解析器、自主度、加密
│
├── sdk/
│   ├── python/              ← Python SDK（REST 客户端）
│   └── typescript/          ← TypeScript SDK
│
├── infra/
│   ├── docker/              ← 每个服务的 Dockerfile
│   └── helm/divine/         ← Helm chart
│
└── docs/                    ← 完整文档
```

---

## 文档

**从 [docs/ROADMAP.md](./docs/ROADMAP.md) 开始** —— 所有功能的唯一入口。

| 文档 | 主题 | 给谁看 |
|----------|-------|----------------|
| [ROADMAP.md](./docs/ROADMAP.md) | 里程碑 M0 → M15 + 建设状态 | 想参与开发的工程师 |
| [PRODUCT.md](./docs/PRODUCT.md) | 愿景、角色、用户旅程 | 产品经理、测试负责人 |
| [ARCHITECTURE.md](./docs/ARCHITECTURE.md) | 技术栈、服务、拓扑 | 开发、DevOps |
| [DATA_MODEL.md](./docs/DATA_MODEL.md) | 数据库结构 + 实体图 | 后端开发 |
| [API.md](./docs/API.md) | REST + WebSocket 契约 | 前端开发、API 使用方 |
| [UI_SPEC.md](./docs/UI_SPEC.md) | 逐屏组件规格 | 前端开发、设计 |
| [MCP_PLUGINS.md](./docs/MCP_PLUGINS.md) | MCP 注册表 + 路由 + 安全 | 开发、DevOps |
| [GENERATORS.md](./docs/GENERATORS.md) | 生成器设计（确定性 + LLM） | 测试工程师、开发 |
| [AUTONOMY.md](./docs/AUTONOMY.md) | 按工作区的自主度开关 | 管理员、测试负责人 |
| [AI_AGENT.md](./docs/AI_AGENT.md) | 提示词 + LangGraph + 工具注册表 | AI / 算法工程师 |
| [BLACKBOX_UI_TESTING.md](./docs/BLACKBOX_UI_TESTING.md) | 黑盒 DOM 引擎 | 测试工程师（只给 URL 就能测） |
| [DESKTOP_TESTING.md](./docs/DESKTOP_TESTING.md) | 桌面端目标（computer-use、Electron、Slint） | 测试工程师（测桌面应用） |
| [DEPLOYMENT.md](./docs/DEPLOYMENT.md) | Compose / Helm / 离线部署 | DevOps、SRE |
| [TROUBLESHOOTING.md](./docs/TROUBLESHOOTING.md) | 技术 FAQ 与常见故障 | 所有人 |

---

## 常见问题（FAQ）

### ❓ Divine 免费吗？
**免费。** Divine 是开源项目（Apache 2.0 许可证），没有订阅费，自托管没有任何限制。

### ❓ 不会写代码能用 Divine 吗？
**能。** 在 Web 控制台里创建和管理测试用例。执行用例需要已验证的工作区 LLM 和 MCP 服务商。

### ❓ 一定要有 AI / LLM 才能用吗？
**手工用例管理不需要。** MCP 执行、测试运行和 AI 功能需要已验证的工作区 LLM。

### ❓ 怎么安装 Divine？
看上面的[三步上手](#三步上手)。就一条命令：`npx @kline/divine onboard`

### ❓ 我的数据安全吗？
**安全。** Divine 是自托管的 —— 数据不出你的服务器。API Key 用 AES-GCM 加密。没有强制遥测。

### ❓ Divine 只能测浏览器吗？
**不是。** Divine 可以测：浏览器（Playwright）、API（HTTP / GraphQL / gRPC）、数据库（Postgres / Mongo / MySQL）、移动端（Appium）、桌面端（Slint、Tauri）、基础设施（Kubernetes），以及任何其他 MCP 服务。

### ❓ 卡住了 / 报错了怎么办？
看 [docs/TROUBLESHOOTING.md](./docs/TROUBLESHOOTING.md)，或者在 [GitHub Issues](https://github.com/kline/divine/issues) 提 issue。

### ❓ 怎么参与贡献？
看 [CONTRIBUTING.md](./CONTRIBUTING.md)。简单说：
1. 先读 [CLAUDE.md](./CLAUDE.md) —— 编码规则
2. 在 [ROADMAP.md](./docs/ROADMAP.md) 里挑一个未勾选的条目
3. 开分支：`feat/<scope>-<short-desc>`
4. 提交信息用 conventional commits（`feat(api): ...`）
5. 推送前确保 `make ci` 通过

### ❓ 有能直接看演示的地方吗？
**有。** 执行 `make demo` → 打开 `http://localhost:3000` → 用 `2213858962@qq.com` / `demo1234` 登录

### ❓ 4000 端口被占用了怎么办？
用 `--port` 换一个：`npx @kline/divine onboard --port 5000`

### ❓ Divine 支持 Windows 吗？
**支持。** Windows、macOS、Linux 都行。确认装了 Node.js ≥ 18 和 uv。

---

## 功能对比

| 能力 | TestRail | Playwright | **Divine** |
|---------|:--------:|:----------:|:-----------:|
| 手工测试用例管理 | ✅ | ❌ | ✅ |
| 自动执行器 | ❌ | ✅ | ✅ |
| 通用 MCP 插件层 | ❌ | ❌ | ✅ |
| AI 生成 / 诊断 | ❌ | ❌ | ✅ |
| 自托管 | ✅ | ✅ | ✅ |
| 自带 LLM（100+ 家） | 不适用 | 不适用 | ✅ |
| 离线 / 隔离网络 | ✅ | ✅ | ✅（自托管模型） |
| 开源 | ❌ | 仅执行器 | ✅ |

---

## 发布

整个工作区共用一个版本号，按一个 `vX.Y.Z` tag 发布。你直接安装的是这两个包：

| 包 | 承载什么 | 升级命令 |
|---------|----------------|-------------|
| [`@kline/divine`](https://www.npmjs.com/package/@kline/divine)（启动器） | 本地平台：Web 控制台 + 全部 Python wheel | `npx @kline/divine@latest onboard` |
| [`@kline/divine-mcp`](https://www.npmjs.com/package/@kline/divine-mcp)（MCP 服务） | IDE 工具 + 生命周期引擎 | `npx -y @kline/divine-mcp@latest` |

**更新日志：** [divine.kline.dev/docs/changelog](https://divine.kline.dev/docs/changelog/)

---

## 参与贡献

1. **先读 [CLAUDE.md](./CLAUDE.md)** —— 编码规范（对 AI 编码代理同样生效）
2. **在 [docs/ROADMAP.md](./docs/ROADMAP.md) 里挑下一个未勾选条目** —— 一个 PR 对应一条验收标准
3. **分支：** `feat/<scope>-<short-desc>`。**提交：** conventional commits（`feat(api): ...`）
4. **推送前：** `make ci` 必须通过（ruff + mypy 严格模式，tsc 严格模式 + ESLint，pytest async + vitest）

另见 [CONTRIBUTING.md](./CONTRIBUTING.md)、[CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md) 和 [SECURITY.md](./SECURITY.md)。

---

## 许可证

Apache License 2.0。见 [LICENSE](./LICENSE)。

## 致谢

构建于 [Model Context Protocol](https://modelcontextprotocol.io)（Anthropic）、[LiteLLM](https://github.com/BerriAI/litellm)（BerriAI）、[LangGraph](https://langchain-ai.github.io/langgraph/)（LangChain）、[`@ai-sdk/react`](https://sdk.vercel.ai/docs) + assistant-ui（Vercel）、shadcn/ui、TanStack，以及 FastAPI / SQLAlchemy / Pydantic 生态之上。

---

<p align="center">
  <a href="https://kline.dev">
    <img src="docs-site/public/assets/brand/kline-logo-mark.png" alt="Kline" width="40">
  </a>
</p>
<p align="center">
  <sub><strong>Divine</strong> 是 <a href="https://kline.dev">Kline</a> 的项目 —— 由 Kline 驱动。</sub>
</p>
