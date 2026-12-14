# 为 Divine 贡献代码

Divine 是一个 MCP 原生的可自托管测试平台：手动测试用例管理、由可插拔 MCP 服务器驱动的确定性执行，以及在你自带 LLM 时叠加的可选 AI 能力。本指南带你从 clone 走到 PR 被合并。

参与本项目即表示你同意遵守我们的[行为准则](./CODE_OF_CONDUCT.md)。

## 快速链接

- [`docs/ROADMAP.md`](./docs/ROADMAP.md) —— 做什么事的唯一入口
- [`docs/PRODUCT.md`](./docs/PRODUCT.md) —— 产品是干什么的，为谁而做
- [`CLAUDE.md`](./CLAUDE.md) —— 完整的编码规则，对人和 AI 代理同样有约束力
- [`SECURITY.md`](./SECURITY.md) · [`CODE_OF_CONDUCT.md`](./CODE_OF_CONDUCT.md) · [`CLA.md`](./CLA.md)
- [Issues](https://github.com/kline6/ai-raunjianceshi/issues/new/choose) · [Discussions](https://github.com/kline6/ai-raunjianceshi/discussions)

动手之前先读 ROADMAP。它决定顺序与范围；若它与其他任何文档冲突，以它为准 —— 并在同一个 PR 里更新那份文档。

## 贡献者许可协议（CLA）

你的第一个 PR 被合并之前，必须先签署我们的[贡献者许可协议](./CLA.md)。这是一次性步骤：打开首个 PR 时，CLA 机器人会留言说明操作，你在该 PR 上回一条评论即完成签署。你的签名记录在 `cla-signatures` 分支上，覆盖之后的所有贡献。PR 会带上 `cla: signed` 或 `cla: not signed` 标签，标明当前状态。

CLA 让项目的许可方式保持灵活（见 [`CLA.md`](./CLA.md) § 4），同时保证你的贡献始终可以按 [Apache License 2.0](./LICENSE) 获得。

## 如何贡献

- **小修复** —— 拼写错误、失效链接、显而易见的 bug：直接开 PR。
- **新增 MCP 服务商、schema 变更、任何会挪动能力层级的东西** —— 先开 issue。这些触及系统其他部分依赖的契约，在代码写出来之前提出异议成本更低。
- **提问** —— 去 Discussions，不要开 issue。
- **安全问题** —— 见 [SECURITY.md](./SECURITY.md)。绝不要开公开 issue。

## 开始上手

本仓库里并排放着两个工作区：

- **Python**，用 [`uv`](https://docs.astral.sh/uv/) 管理 —— `apps/api`、`apps/runner`，以及 `packages/{agent,core,db,mcp,shared,lifecycle}`。
- **Node**，用 [`pnpm`](https://pnpm.io/) 管理 —— `apps/web`、`packages/mcp-npx`、`docs-site`。根目录没有 `package.json`；前端命令以 `apps/web` 为工作目录运行。

你需要 Python 3.12（工作区锁定 `>=3.12,<3.13`）以及带 pnpm 的 Node 22。`.python-version` 与 `.node-version` 记录了 CI 使用的确切版本。

### 选择你的环境

边开发边跑 Divine 有两种方式，二者不可互换。按你正在改的东西来选：

| | **Docker 栈** | **本地 bundle（npx）** |
|---|---|---|
| 你在改什么 | `apps/api`、`apps/web`、`apps/runner`、`packages/*` | `packages/divine-npx`、打包、首次运行体验 |
| 数据库 | Postgres + pgvector | SQLite，位于 `./.divine/` |
| 还会跑 | Redis、MinIO | 都不跑 —— 本地 supervisor 替代 ARQ worker |
| 仪表盘在哪 | `:3000` 上的 Vite，反向代理到 `:4000` 的 API | 一个进程在 `:4000` 上同时提供两者 |
| 热重载 | 有，前后端都有 | 没有 —— 重新构建并重启 |
| 依赖 Postgres 的测试 | 会跑 | **自动跳过** |
| 需要 Docker | 需要 | 不需要 |

**多数贡献都该用 Docker 栈。** 如果你改的是启动器本身，或者手上没有 Docker，可以选本地 bundle —— 但在依赖一次绿色的测试结果之前，先看下面关于跳过测试的提醒。

### Docker 栈

```bash
git clone https://github.com/kline6/ai-raunjianceshi
cd ai-raunjianceshi

# Services first: the last two steps of `make setup` migrate and seed the
# database, so they fail against a Postgres that is not up yet.
docker compose -f infra/docker/docker-compose.yml --profile zero up -d

make setup      # .env → uv sync + pnpm install + pre-commit hooks → migrate → seed
make dev        # API (:4000) + web (:3000) + ARQ runner, together
```

在 `:3000` 打开仪表盘。Vite 开发服务器把 `/api` 代理到 `:4000`，所以前后端都热重载。

如果你在宿主机上而不是 compose 里跑 Postgres 与 Redis，先读 [`CLAUDE.md`](./CLAUDE.md) 里「本地运行平台」一节 —— 有两个默认值指向 compose 里的主机名，它们造成的故障看起来与原因毫无关系。

### 本地 bundle（npx）

这是产品的交付形态：一条命令、SQLite、无需跑任何服务。要在你的工作树上而不是已发布的版本上试它，先构建 bundle 资产并让启动器指向它们：

```bash
bash scripts/build-bundle-assets.sh            # → dist/bundle/{web,wheels}

cd ~/some-project                              # any directory you want to test in
DIVINE_BUNDLE_WHEELS_DIR=<repo>/dist/bundle/wheels \
DIVINE_BUNDLE_WEB_DIST=<repo>/dist/bundle/web \
node <repo>/packages/divine-npx/bin/divine.js up
```

然后再用 `divine.js down` 停止、`status` 查看状态、`onboard` 走引导式首次运行。如果目录看起来不像项目根，加上 `--yes`。

在为此搭进一个下午之前，有几件事值得先知道：

- **每次改代码后都要重建 bundle。** 启动器把 wheel 装进 `./.divine/.venv`，所以改源码在你重跑 `build-bundle-assets.sh` 之前毫无效果。wheel 变动时该 venv 会自行重装，但**前端**那一半是独立的构建 —— 两边都要重建。
- **这里的仪表盘由 API 提供**，与 Docker 栈不同。`/api`、`/auth` 或 `/ws` 下任何没有路由匹配的请求都会返回 404，提示 API 比 Web bundle 旧。看到这个就说明你两半不同步。
- **管理员凭证在首次运行时生成**，写入 `./.divine/credentials.json`。该文件还存着加密密钥和一枚 API 密钥 —— 绝不要把它贴进 issue、PR 或截图。
- **依赖 Postgres 的测试在没有可达数据库时会自动跳过**，所以 `make test` 可能跑过几乎为零的东西却报告成功。检查跳过数量，并在开 PR 之前对 Docker 栈跑一遍测试集。

## 构建、lint、测试

一切都包在 Makefile 里。完整列表跑 `make help`。

```
make lint            # ruff check + ruff format --check
make lint-fix        # ruff --fix + format
make typecheck       # mypy strict, one call per package
make test            # pytest (asyncio strict mode)
make test-cov        # pytest with coverage
make lint-web        # eslint --max-warnings=0
make typecheck-web   # tsc --noEmit
make test-web        # vitest
make check-all       # every linter and typechecker, no tests
make ci              # check-all + test + test-web
```

**开 PR 之前先跑 `make ci`。**

有两处调用是有意限定范围的，把它们合并会弄坏构建：

- `ruff` 针对 `apps packages` 运行，不是 `.`
- `mypy` **按包各跑一次**。单独一条 `mypy .` 会报「Duplicate module named conftest」而失败。

`pre-commit`（由 `make setup` 安装）会对你改动的文件跑 ruff、ruff-format、mypy 和一次密钥扫描。

如果你用的是本地 bundle，本地 `make test` 变绿本身并不构成证明 —— 见上面关于跳过数量的提醒。

### CI 覆盖了什么

`.github/workflows/ci.yml` 门禁每个 PR：

| 任务 | 它跑什么 |
|---|---|
| `changes` | 路径过滤；没有相关文件变动时，下面的任务会被跳过 |
| `python-lint` | ruff check、ruff format --check、按包跑 mypy |
| `python-test` | 对 pgvector + redis 跑 pytest，前置 `alembic upgrade head`；同时重新导出 OpenAPI 规格，若 `packages/shared/openapi.json` 已过期则失败 |
| `ts-lint` | 在 `apps/web` 下跑 `pnpm typecheck` + `pnpm lint` |
| `ts-test` | vitest |
| `web-lighthouse` | 前端预算；软失败 |
| `build-images` | 四个 Docker 镜像，在 lint 与测试任务都通过之后构建 |
| `version-floor` | 证明已发布的 npx/uvx 包在 Node 18 与 Python 3.11 上仍能启动 |
| `mcp-package` | npx 与 uvx 打包的冒烟测试 |

端到端测试集、离线（air-gapped）检查与 eval 工具链跑在各自的工作流里，按计划或按需触发。

## 新增内置 MCP 服务商

MCP 就是插件层，所以新增一个服务商会牵动五个地方，而编译器一个都不会提醒你 —— 注册表、进程内运行时的懒加载模块清单、内置规格及其工具目录、默认路由表，以及文档。检查清单在 [`CLAUDE.md`](./CLAUDE.md) § 5；照着它做，别凭记忆，并在动手之前先开一个 issue。

## 提交约定

提交遵循 [Conventional Commits](https://www.conventionalcommits.org/)，由 `release-please` 解析它们来生成变更日志与版本号提升。没有任何东西是手工定版本的。

整个工作区共享**一个版本号**和**一个 `vX.Y.Z` 标签**。release-please 跟踪一个以仓库根为源的单一包，并把该版本号盖到每个版本文件上；合并 release PR 会打上 `vX.Y.Z` 标签，所有发布工作流都由它触发：

| 路径 | 发布为 |
|------|--------------|
| `.` → `packages/divine-npx` | npm `@kline/divine` + GHCR 镜像 |
| `packages/mcp-npx` | npm `@kline/divine-mcp` |
| `packages/lifecycle` | PyPI `kline-divine-lifecycle` |
| `sdk/typescript` | npm `@kline/divine-sdk` |
| `sdk/python` | PyPI `kline-divine-sdk` |
| `cli` | PyPI `kline-divine-cli` |

每次发布都会发布所有包，无论它们有没有改动 —— 这就是单一版本号的代价，换来的是六个包号永远不会互相不一致。请使用具体的提交作用域（`feat(mcp):`、`fix(launcher):`、`feat(cli):`），这样变更日志仍能显示一次发布里哪些部分真的动了。

`packages/mcp-npx` 在 `prepack` 阶段把 lifecycle 源码内联进来。CI 仍然强制要求：改动 `packages/lifecycle` 时必须同时触及 `packages/mcp-npx`（`Lifecycle change bumps the npm package` 任务），这样内联副本永远不会漂移。

其余包 —— `apps/*` 与 `packages/{core,db,mcp,shared,agent}` —— 从不单独发布；它们随启动器 bundle 一起交付，其 `version` 字段不做维护。

- 类型：`feat`、`fix`、`chore`、`refactor`、`docs`、`test`、`build`、`ci`
- 标题 ≤ 72 字符，祈使语气，结尾不加句号
- 正文按 72 列折行，解释**为什么** —— diff 已经展示了改了什么
- 一个提交只做一个逻辑改动，这样 `git revert` 始终安全且明确
- 绝不要手工编辑 `release-please` 管理的变更日志小节

## 分支与拉取请求

从 `main` 切分支，按首个提交的类型命名：`feat/...`、`fix/...`、`refactor/...`、`chore/...`、`docs/...`。

- 一个 PR = 一条 ROADMAP 验收标准。引用它（`Closes #M4-9`）。
- 填好 PR 模板：改了什么、对应哪条 ROADMAP 标准、检查清单、备注。
- 只勾选你真正跑过的测试计划项。一个诚实未勾的框，远比一个没人核实过的已勾框有用。
- CI 绿 + 一个评审，然后压缩合并。

### AI 辅助的拉取请求

用 AI 助手写的贡献是受欢迎的，不需要特殊标签。两个条件：展示你实际跑过的命令，并且能够解释你所提议的代码。作者讨论不了的 PR 就是不可评审的，无论它是谁或什么东西写的。

这两个条件恰好是助手们自身不擅长的 —— 它们会把跳过了的测试集报成通过，会描述一个自己推断而非核实过的原因。[ForgeGuard](https://github.com/kline/ForgeGuard) 就是为了让它们守住这些而存在，我们建议这里的 AI 辅助工作都用它：

```bash
forgeguard init            # install rules and hooks for your agent
forgeguard gate            # static rules + this repo's quality commands
forgeguard review          # the same, over changed files only
```

它还会在一次会话中跟踪一个目标及其证据（`forgeguard task`），于是代理声称自己验证过的内容与它实际跑过的内容始终挂在一起。可选，CI 中没有任何东西依赖它 —— `.forgeguard/` 已被 gitignore，永远不会进入你的 diff。

## 报告 bug 与提功能请求

用 GitHub 的 issue 模板。安全问题**不要开公开 issue** —— 见 [SECURITY.md](./SECURITY.md)。

## 许可

本项目以 [Apache License 2.0](./LICENSE) 授权。参与贡献即表示你同意[贡献者许可协议](./CLA.md)的条款，该协议将你的贡献以 Apache 2.0 授权，并授予维护者其中所述的权利。
