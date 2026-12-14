---
title: 从源码安装
description: 用 uv 和 pnpm 搭建 Divine 开发环境，运行开发服务器，并试用带数据的演示。
---

当你想要基于 Divine 开发或为它贡献代码时，从仓库检出运行。应用进程
（API、Web、执行器）直接在你的机器上原生运行；只有数据存储跑在 Docker 里。

## 环境要求

- Python 3.12 与 [uv](https://docs.astral.sh/uv/)
- Node.js 20 与 [pnpm](https://pnpm.io/)
- Docker（用于 Postgres、Redis 和 MinIO）

Python 依赖以 uv workspace 管理，前端依赖以
pnpm workspace 管理。

## 搭建

克隆并启动支撑服务：

```bash
git clone https://github.com/kline6/ai-raunjianceshi && cd ai-raunjianceshi
docker compose -f infra/docker/docker-compose.yml up -d postgres redis minio
```

然后执行一次性搭建：

```bash
make setup
```

`make setup` 串联四个目标：

1. `make env`：若缺失则把 `.env.example` 复制为 `.env`
2. `make install`：`uv sync --all-extras --dev`、在 `apps/web` 中执行 `pnpm install`，
   并安装 pre-commit 钩子
3. `make migrate`：应用 Alembic 迁移（`alembic upgrade head`）
4. `make seed`：用开发数据填充数据库

填充会创建三个账号，密码都是 `admin123`：

| 账号 | 角色 |
|---------|------|
| `zhangmin@example-retail.local` | OWNER |
| `zhaolei@example-retail.local` | ADMIN |
| `sunhao@example-retail.local` | QA |

## 启动开发服务器

```bash
make dev
```

这会同时启动全部三个进程；Ctrl-C 会停止它们：

- API 位于 <http://localhost:4000>（FastAPI，带热重载；交互式文档在
  `/docs`）
- Web 位于 <http://localhost:3000>（Vite 开发服务器）
- 执行器（从 Redis 拉取任务的 ARQ worker）

只需要其中一个时，可以单独启动：

```bash
make dev-api      # FastAPI on :4000, hot reload
make dev-web      # Vite on :3000
make dev-runner   # ARQ worker
```

## 试用演示

想最快看到完整的「生成并执行」闭环，用内置演示。它的一切
都跑在 Docker 里，所以在 `make setup` 之前也能用：

```bash
make demo
```

这会构建并启动整套服务以及 **Brewly**——一个小型咖啡店演示
应用——并基于 Brewly 的 PRD 生成的测试集填充数据：

- Web UI：<http://localhost:3000>，用 `demo@example.com` / `demo1234` 登录
- Brewly 应用：<http://localhost:8089>

配置并校验工作区 LLM，然后打开 **Test Cases**，选择
Brewly 测试集并执行。该测试集会针对正在运行的应用执行 API 步骤和浏览器步骤。

## 常用的 make 目标

执行 `make help` 查看完整列表。最常用的是：

| 目标 | 作用 |
|--------|------|
| `make dev` | 同时启动 API + Web + 执行器 |
| `make migrate` | 应用待执行的 Alembic 迁移 |
| `make migrate-new m="add x"` | 创建新的迁移 |
| `make seed` | 填充开发数据 |
| `make lint` / `make lint-fix` | Ruff 检查 / 自动修复 |
| `make typecheck` | 按包执行 mypy strict |
| `make test` | Python 测试（pytest） |
| `make test-web` | 前端测试（Vitest） |
| `make check-all` | 全部 linter 与类型检查，不跑测试 |
| `make ci` | CI 运行的全部内容：lint + 类型检查 + 测试 |
| `make e2e-real` | 真实后端端到端测试集（启动 api + web + 执行器） |
| `make docker-up-local` | 带 Ollama profile 的 Compose 服务栈 |

## 质量门禁

推送之前，`make ci` 必须通过。它与 CI 运行的是同一套：

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy .                     # strict, no Any
uv run pytest                     # pytest-asyncio strict mode
pnpm -C apps/web typecheck && pnpm -C apps/web test
```

## 贡献代码

如果你打算提交 pull request：

- 分支命名：`feat/<scope>-<short-desc>`
- 提交信息：[Conventional Commits](https://www.conventionalcommits.org/)，例如
  `feat(api): add X`
- 仓库中的 `docs/ROADMAP.md` 是领取工作的唯一入口；
  一个 PR 对应一条验收标准
- 首次 PR 时通过在 CLA 机器人下回复即可签署一次性的贡献者许可协议；
  项目以 Apache-2.0 授权

完整规则见仓库中的 `CONTRIBUTING.md` 和 `CLAUDE.md`。

## 下一步

- [快速开始](/docs/guides/getting-started/)：10 分钟用户路径
- [Docker Compose 安装](/docs/install/docker/)：不检出代码直接运行
- [故障排查](/docs/help/troubleshooting/)：常见搭建问题
