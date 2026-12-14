# @kline/divine-mcp

[![M8ven Live Monitored](https://m8ven.ai/badge/mcp/kline-divine-1du7t4)](https://m8ven.ai/mcp/kline-divine-1du7t4)

一条命令运行 [Divine](https://github.com/kline6/ai-raunjianceshi) MCP 服务器：

```bash
npx -y @kline/divine-mcp
```

Divine 把你的 IDE 代理（Claude Code、Cursor、Codex —— 任何会说
[MCP](https://modelcontextprotocol.io) 的工具）变成一名 QA 自动化工程师：分析
项目、生成可运行的测试、带证据（视频、逐步截图）执行它们，并把结果发布到 Divine 服务器。

它内置一个**黑盒 DOM 测试引擎** —— 完全不需要仓库访问权限就能测任何 Web
应用：一个 URL、一组测试凭证、一份范围说明就够了。工作区必须有一个已校验的
LLM；服务商凭证在服务器上保持加密。

## 快速开始

```bash
npx -y @kline/divine-mcp init
```

一条命令：检测你的 IDE（Claude Code、Cursor、Windsurf）与应用框架
（Next.js、Vite、Express、Django），询问你的 Divine 服务器凭证，然后写入
`divine.config.json` 并把 Divine 条目合并进你 IDE 的 MCP 配置
（你其它的 MCP 服务器会被保留）。

然后重启你的 IDE，对代理说：**“测试我的应用”**。

也想要整套平台（含 Web 仪表盘）跑在你的笔记本上？`npx @kline/divine onboard`
一条命令就能启动它，并替你接好同一份 MCP 配置 —— 见 [`@kline/divine`](https://www.npmjs.com/package/@kline/divine)。
本包是「只要 MCP 服务器」的路线。

非交互模式（CI / 脚本）：

```bash
npx -y @kline/divine-mcp init --ide cursor \
  --api-url https://divine.example.com --api-key sk_divine_… --yes
```

参数：`--ide claude-code|cursor|windsurf`、`--base-url`
（框架无法自动识别时的应用 URL）、`--api-url` / `--api-key`
以及 `--yes`（接受检测到的默认值，不再提问）。

## 环境要求

- Node.js ≥ 18（用于运行本启动器）
- `PATH` 上有 Python ≥ 3.11（服务器本身；只用标准库，无需安装任何东西）。
  用 `DIVINE_PYTHON=/path/to/python` 覆盖解释器。
- 前端测试执行会按需准备 Playwright/Chromium。

## IDE 配置

最快的方式 —— 让安装器替你写配置：

```bash
npx -y @kline/divine-mcp login                        # save API URL + key once (TTY)
npx -y @kline/divine-mcp install                      # pick a client (arrow keys + type to filter)
npx -y @kline/divine-mcp install --client claude-code # or target one directly
npx -y @kline/divine-mcp doctor                       # inspect every client's config target
```

`login` 把凭证存到 `~/.config/divine/credentials.json`（chmod 600），之后每次
`install` 都复用它，并把正确的 `env` 块写进所选的客户端。支持的目标：

| `--client`        | 写入 / 委托给 |
|-------------------|-----------------------|
| `claude-code`     | `~/.claude.json`（`--scope project` → `./.mcp.json`） |
| `claude-desktop`  | Claude 支持目录下的 `claude_desktop_config.json` |
| `cursor`          | `~/.cursor/mcp.json` |
| `codex`           | 委托给 `codex mcp add` |
| `gemini-cli`      | 委托给 `gemini mcp add` |
| `vscode`          | 委托给 `code --add-mcp`（VS Code 里的 GitHub Copilot） |
| `copilot-cli`     | `~/.copilot/mcp-config.json` |
| `opencode`        | `opencode.jsonc` |
| `antigravity`     | `~/.gemini/antigravity/mcp_config.json` |
| `antigravity-cli` | `~/.gemini/config/mcp_config.json` |
| `hermes`          | 委托给 `hermes mcp add`（`~/.hermes/config.yaml`） |
| `openclaw`        | `~/.openclaw/openclaw.json`（`mcp.servers`） |
| `cline`           | VS Code Cline `globalStorage` 里的 MCP 设置 |
| `roo`             | VS Code Roo Code `globalStorage` 里的 MCP 设置 |
| `generic-json`    | 打印一段可移植配置片段，不写任何文件 |

参数：`--name`（条目名，默认 `divine`）、`--api-url` / `--api-key`
（跳过已保存的凭证）、`--print`、`--dry-run`、`--force`。

更想手动接？把它加到你项目的 `.mcp.json`（Claude Code）或等价的 MCP 配置里：

```json
{
  "mcpServers": {
    "divine": {
      "command": "npx",
      "args": ["-y", "@kline/divine-mcp"],
      "env": {
        "DIVINE_API_URL": "http://localhost:4000",
        "DIVINE_API_KEY": "sk_divine_…"
      }
    }
  }
}
```

`DIVINE_API_URL`/`DIVINE_API_KEY` 把流水线接到自托管的 Divine 服务器，让用例、
执行与证据落到 Web TCM 里。在工作区拥有已校验的 LLM 之前，MCP 启动会停住。
所有补全都走服务器的 `/llm/complete` 代理，因此服务商密钥永远不会进入 MCP 客户端配置。

## 代理能拿到什么

33 个工具，四条工作流：

| 工作流 | 工具 | 依赖 |
|---|---|---|
| 基于仓库的生命周期 | `analyze_project`, `generate_test_cases`, `run_tests`, `generate_report`, … | 一份检出 + `divine.config.json` |
| TCM 编写与执行 | `create_test_case`, `run_test_case`, `get_test_case`, `list_test_cases`, `list_suites` | `suite_id` / `case_id` + `DIVINE_API_KEY` |
| 黑盒（无仓库） | `bootstrap_project`（浏览器设置向导）、`blackbox_discover_app`、`blackbox_generate_playwright_tests`、`blackbox_run_playwright_tests`、`blackbox_summarize_findings`, … | 一个 URL + 凭证 |
| PRD 驱动 | 带 `prd_file`（markdown）的 `blackbox_generate_playwright_tests` | 一份 PRD + 一个工作区 LLM |

完整工具参考：[docs/MCP_PLUGINS.md](https://github.com/kline6/ai-raunjianceshi/blob/main/docs/MCP_PLUGINS.md)
以及 [docs/BLACKBOX_UI_TESTING.md](https://github.com/kline6/ai-raunjianceshi/blob/main/docs/BLACKBOX_UI_TESTING.md)。

## CLI

```bash
npx -y @kline/divine-mcp --help      # usage + config snippet
npx -y @kline/divine-mcp --version
```

## 工作原理

本包内嵌 `divine_lifecycle` Python 模块（仅标准库）与一个轻量 Node 启动器，
后者把它作为 stdio MCP 服务器启动。不用 pip install，不用 virtualenv，不用守护进程。

生命周期源码在 `prepack` 阶段从 `packages/lifecycle` 复制过来，所以生命周期改动
会随一个新的 `@kline/divine-mcp` 补丁版本发布。独立的 PyPI 包保持自己的版本号。

## 许可证

Apache-2.0 —— 见 [LICENSE](./LICENSE)。
