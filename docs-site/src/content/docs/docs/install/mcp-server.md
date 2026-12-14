---
title: 安装 MCP 服务器
description: 用 npx 运行 Divine MCP 服务器，并一条命令接入 Claude Code、Cursor 或 Windsurf。
---

Divine MCP 服务器把你的 IDE 智能体变成一名 QA 工程师：它分析
项目、生成可运行的测试、带产物证据地执行它们，并能把结果发布到
Divine 服务器。它由一个 `npx` 命令启动，因此没有需要长期
安装的东西。

## 环境要求

- Node.js 18 或更高（运行启动器）
- `PATH` 中有 Python 3.11 或更高（运行服务器本体；仅用标准库，无需
  pip 安装）。可用 `DIVINE_PYTHON=/path/to/python` 覆盖解释器。
- 前端测试执行会在目标项目内按需准备 Playwright 与 Chromium。
  不会全局安装任何东西。

## 运行服务器

```bash
npx -y @kline/divine-mcp
```

这会启动一个 stdio MCP 服务器。一旦它出现在 MCP 配置中，你的 IDE
就会替你启动它，因此你很少需要手工运行。`npx @kline/divine-mcp mcp`
就是同一条命令加上显式子命令。

偏好 Python 原生方式？同一个服务器也在 PyPI 上发布：

```bash
uvx --from kline-divine-lifecycle divine-mcp
```

## 引导式配置：`init`

最快把所有东西接好的是 `init`。在你想要测试的项目根目录下运行：

```bash
npx -y @kline/divine-mcp init
```

`init` 做四件事：

1. **探测你的 IDE。** 它查找项目标记：`.mcp.json` 或
   `.claude/` 目录意味着 Claude Code，`.cursor/` 目录意味着 Cursor。
   Windsurf 把 MCP 配置放在你的主目录，因此它没有项目
   标记：用 `--ide windsurf` 显式选择它。
2. **探测你的应用框架。** 基于 Node 的框架（Next.js、Nuxt、
   SvelteKit、Astro、Remix、Qwik、Gatsby、CRA、Vite、Vue、Angular、Express、
   NestJS、Fastify、Koa、Hapi、AdonisJS）从 `package.json`
   依赖中读取。Node 之外：存在 `manage.py` 文件意味着 Django；
   `requirements.txt`/`pyproject.toml` 中出现 `fastapi` 或
   `flask` 意味着 FastAPI/Flask；`Gemfile` 中出现
   `rails` gem 意味着 Rails；`composer.json` 中出现 `laravel/framework`
   意味着 Laravel；`go.mod` 中出现 `gin`/`echo`/`fiber` 意味着
   对应的 Go 框架；`Cargo.toml` 中出现 `actix-web`/`axum`/`rocket`
   意味着对应的 Rust 框架。探测结果决定测试模式（`frontend` 或
   `backend`）与应用 `baseUrl`。若什么都没探测到，`init` 会询问
   一个 base URL（默认 `http://localhost:3000`）。
3. **写入 `divine.config.json`** 到项目根目录，除非它已经存在。
   已有配置永远不会被覆盖。
4. **把 `divine` 条目合并进你 IDE 的 MCP 配置。** 写入是
   合并安全的：你其它的 MCP 服务器会被保留，且写入前会生成一份
   `.bak` 配置文件备份。

完成后，重启你的 IDE 并对智能体说："test my app"。

### 参数

| 参数 | 取值 | 用途 |
|------|--------|---------|
| `--ide` | `claude-code`、`cursor`、`windsurf` | 跳过 IDE 探测 |
| `--base-url` | URL | 框架无法自动探测时的应用 base URL |
| `--api-url` | URL | Divine 服务器 API URL（默认 `http://localhost:4000`） |
| `--api-key` | `sk_divine_...` | Divine 服务器 API key |
| `--yes`、`-y` | | 接受探测出的默认值，永不提问（CI 与脚本） |

### 服务器连接

`init` 会把 `DIVINE_API_URL` 和 `DIVINE_API_KEY` 写入 MCP 条目，这样
测试用例、执行和产物证据都会发布到
[自托管 Divine 服务器](/docs/install/docker/)的 Web TCM 中。MCP 启动时会校验
该 key，并要求工作区 LLM 状态为 `ready`。

:::note
API key 是必需的。使用 `--yes`（非交互）时，若不传 `--api-key`，
`init` 会失败。请在 Divine Web UI 中创建 key。
:::

### 非交互示例

```bash
# Cursor, credentials on the command line
npx -y @kline/divine-mcp init --ide cursor \
  --api-url https://divine.example.com --api-key sk_divine_xxx --yes
```

## 只保存一次凭据：`login`

```bash
npx -y @kline/divine-mcp login
```

`login` 会提示输入 API URL 与 key，并以 `chmod 600` 保存到
`~/.config/divine/credentials.json`。之后每次 `install` 都会复用它们，
因此你永远不需要粘贴两次 key。`login` 需要 TTY；
在脚本中请改为给 `install` 传 `--api-url` 和 `--api-key`。

## 安装到指定客户端：`install`

`init` 覆盖 Claude Code、Cursor 和 Windsurf。`install` 支持更长的
客户端列表，并给你更细的控制：

```bash
npx -y @kline/divine-mcp install                      # interactive picker (TTY)
npx -y @kline/divine-mcp install --client claude-code # target one client directly
```

| `--client` | 写入或委托给 |
|------------|------------------------|
| `claude-code` | `~/.claude.json`（`--scope project` 写入 `./.mcp.json`） |
| `claude-desktop` | Claude 支持目录中的 `claude_desktop_config.json` |
| `cursor` | `~/.cursor/mcp.json` |
| `windsurf` | `~/.codeium/windsurf/mcp_config.json` |
| `codex` | 委托给 `codex mcp add` |
| `gemini-cli` | 委托给 `gemini mcp add` |
| `vscode` | 委托给 `code --add-mcp`（VS Code 中的 GitHub Copilot） |
| `copilot-cli` | `~/.copilot/mcp-config.json` |
| `opencode` | `opencode.jsonc` |
| `antigravity` | `~/.gemini/antigravity/mcp_config.json` |
| `antigravity-cli` | `~/.gemini/config/mcp_config.json` |
| `generic-json` | 打印一段可移植片段，不写任何文件 |

参数：`--client`、`--name`（条目名，默认 `divine`）、`--scope
global|project`（仅 Claude Code）、`--api-url` / `--api-key`（跳过已保存的
凭据）、`--print`（显示将要写入的 JSON）、`--dry-run`
（预览但不写入）、`--force`（覆盖已有条目）。

以文件为目标的客户端会就地合并并生成 `.bak` 备份。若已存在名为
`divine` 且内容不同的条目，`install` 会停止，除非你
传 `--force`。

## 检查你的配置：`doctor`

```bash
npx -y @kline/divine-mcp doctor
```

`doctor` 会报告 `PATH` 上是否有 Python 3.11+、是否存在已保存的凭据，
以及每个受支持客户端的配置目标（文件存在、
文件将被创建、或 CLI 缺失）。用
`--client <target>` 只看一个客户端。

## 各 IDE 的配置

### Claude Code

`init` 写入项目级的 `./.mcp.json`。要手工接线，把下面这段加入
项目根目录的 `.mcp.json`（或全局条目用 `~/.claude.json`）：

```json
{
  "mcpServers": {
    "divine": {
      "command": "npx",
      "args": ["-y", "@kline/divine-mcp"],
      "env": {
        "DIVINE_API_URL": "http://localhost:4000",
        "DIVINE_API_KEY": "sk_divine_xxx"
      }
    }
  }
}
```

### Cursor

`init` 写入项目级的 `./.cursor/mcp.json`；`install --client
cursor` 写入全局的 `~/.cursor/mcp.json`。手工配置：

```json
{
  "mcpServers": {
    "divine": {
      "command": "npx",
      "args": ["-y", "@kline/divine-mcp"],
      "env": {
        "DIVINE_API_URL": "http://localhost:4000",
        "DIVINE_API_KEY": "sk_divine_xxx"
      }
    }
  }
}
```

### Windsurf

Windsurf 把 MCP 配置保存在你的主目录，因此自动探测
找不到它。请显式选择：

```bash
npx -y @kline/divine-mcp init --ide windsurf
```

这会写入 `~/.codeium/windsurf/mcp_config.json`。手工配置的形状
相同：

```json
{
  "mcpServers": {
    "divine": {
      "command": "npx",
      "args": ["-y", "@kline/divine-mcp"],
      "env": {
        "DIVINE_API_URL": "http://localhost:4000",
        "DIVINE_API_KEY": "sk_divine_xxx"
      }
    }
  }
}
```

## 环境变量

| 变量 | 用途 |
|----------|---------|
| `DIVINE_API_URL` | Divine 服务器 API URL；启动时必需 |
| `DIVINE_API_KEY` | Divine 服务器 API key；启动时必需 |
| `DIVINE_PYTHON` | Python 3.11+ 解释器的路径，若不在 `PATH` 上时使用 |

API URL 与 key 是必需的。服务商凭据不会放进
MCP 配置；Divine API 读取已校验的工作区 LLM 配置
并代理补全请求，而不暴露它的密钥。

:::tip
还有一个 `ci` 子命令（`npx -y @kline/divine-mcp ci`），它在 CI 中运行
完整生命周期、在 pull request 上留下评论，并以
合并门禁的状态码退出。参见[使用 GitHub Actions 做 CI](/docs/guides/ci-github-action/)。
:::

## 下一步

- [快速开始](/docs/guides/getting-started/)：10 分钟上手路径
- [教程：你的第一次执行](/docs/guides/tutorial/)：完整实战示例
- [MCP 工具参考](/docs/reference/mcp-tools/)：智能体能拿到的每个工具
- [用 Docker 安装完整平台](/docs/install/docker/)
