---
title: CLI 参考
description: Divine 的三套命令行入口——npx MCP 启动器、Python 生命周期 CLI 与平台 CLI——以及每一个参数。
---

Divine 提供三套命令行入口，各司其职：

| 入口 | 调用方式 | 职责 |
|---|---|---|
| npx 启动器 | `npx -y @kline/divine-mcp` | 启动 MCP 服务器、为 IDE 完成入驻、运行 CI |
| 生命周期 CLI | `divine`（来自 `kline-divine-lifecycle`） | 黑盒执行与配置驱动的生命周期 |
| 平台 CLI | `divine`（来自 `cli/` 包） | 与运行中的 Divine 服务器交互：触发执行、列出测试用例与 MCP 服务商 |

:::caution
两个 Python 包都会注册 `divine` 控制台脚本。当前环境中安装了哪个包，哪个就生效。
要明确区分，请用 `python -m divine_lifecycle.cli` 调生命周期 CLI，
用 `python -m divine_cli.main` 调平台 CLI。
:::

## npx @kline/divine-mcp

npm 启动器。需要 Node.js >= 18 以及 `PATH` 上的 Python >= 3.11（可用
`DIVINE_PYTHON=/path/to/python` 覆盖解释器）。MCP 服务器本体是内置的、仅用标准库的
Python；不需要 pip 安装任何东西。

```bash
npx -y @kline/divine-mcp                    # start the stdio MCP server (default)
npx -y @kline/divine-mcp mcp                # same, explicit subcommand
npx -y @kline/divine-mcp init               # zero-config onboarding (detect IDE + framework)
npx -y @kline/divine-mcp install            # interactive client picker (TTY)
npx -y @kline/divine-mcp login              # save API URL + key once
npx -y @kline/divine-mcp doctor             # check client config targets
npx -y @kline/divine-mcp ci                 # run tests in CI, comment on the PR, exit-code gate
npx -y @kline/divine-mcp --help             # -h works too
npx -y @kline/divine-mcp --version          # -v; bundled server version
```

### `mcp`（默认）

启动 stdio MCP 服务器（`python -m divine_lifecycle.mcp_server`）。这正是你
IDE 的 MCP 配置应当运行的命令。参见[安装 MCP 服务器](/docs/install/mcp-server/)与
[MCP 工具参考](/docs/reference/mcp-tools/)。

### `init`

零配置入驻：探测你的 IDE 与应用框架，写入 `divine.config.json`，
并把 Divine 条目合并进该 IDE 的 MCP 配置（已有 MCP 服务器会被保留）。

| 参数 | 取值 | 含义 |
|---|---|---|
| `--ide` | `claude-code` \| `cursor` \| `windsurf` | 目标 IDE（跳过自动探测） |
| `--base-url` | URL | 框架无法自动探测时的应用 URL |
| `--api-url` | URL | Divine 服务器 URL |
| `--api-key` | key | Divine API 密钥 |
| `--yes`、`-y` | | 接受探测出的默认值，不提问（CI / 脚本） |

```bash
npx -y @kline/divine-mcp init --ide cursor \
  --api-url https://divine.example.com --api-key sk_divine_... --yes
```

### `install`

为指定客户端写入（或委托写入）MCP 条目。在 TTY 上不带参数运行时，
会打开交互式选择器。

| 参数 | 含义 |
|---|---|
| `--client <target>` | 要配置的客户端（见下表） |
| `--name` | 客户端配置中的条目名（默认 `divine`） |
| `--scope global\|project` | 对 `claude-code`：`project` 写入 `./.mcp.json` 而不是 `~/.claude.json` |
| `--api-url` / `--api-key` | 使用这些凭据而不是已保存的凭据 |
| `--print` | 打印生成的配置片段 |
| `--dry-run` | 只显示将要写入的内容而不写入 |
| `--force` | 覆盖已有条目 |

支持的 `--client` 目标：`claude-code`、`claude-desktop`、`cursor`、`windsurf`、
`codex`（委托给 `codex mcp add`）、`gemini-cli`（委托给 `gemini mcp add`）、
`vscode`（委托给 `code --add-mcp`）、`copilot-cli`、`opencode`、`antigravity`、
`antigravity-cli` 以及 `generic-json`（打印可移植片段，不写任何文件）。

### `login`

一次性提示输入 API URL 与 key，并保存到
`~/.config/divine/credentials.json`（权限 600；可用 `DIVINE_CONFIG_DIR`
覆盖目录）。之后每次 `install` 都会复用它们。

### `doctor`

检查每个已知客户端的配置目标，并报告是否存在 Divine 条目。

### `ci`

在 CI 中运行完整生命周期、渲染 PR 评论，并以合并门禁的状态码退出。
`ci` 之后的所有参数（包括 `--help`）都会转发给
`python -m divine_lifecycle.ci`（Python argparse）：

| 参数 | 默认值 | 含义 |
|---|---|---|
| `--config` | `divine.config.json` | 要运行的配置文件 |
| `--dry-run` | 关闭 | 只打印 markdown 评论而不发布（本地调试） |

退出码：`0` 全部测试通过，`1` 至少一个测试失败，`2` 基础设施错误（包括缺少
Python 解释器或打包问题）。未探测到受支持的 CI 平台或 token 时，
评论会被打印而不是发布，且命令不会因此失败。参见
[使用 GitHub Actions 做 CI](/docs/guides/ci-github-action/)。

## 生命周期 CLI（`divine`，Python）

由 `kline-divine-lifecycle` 包安装（也可用 `python -m divine_lifecycle.cli` 运行）。
它与 MCP 启动及其工作区就绪检查是分开的。

### `divine zero blackbox` / `divine zero ui`

从 URL 做黑盒 DOM 测试，不需要仓库。`ui` 是 `blackbox` 的别名。需要
`--url` 或 `--config`。依次执行发现、生成、执行、汇总（设置了
`DIVINE_API_URL` / `DIVINE_API_KEY` 时，执行阶段会自动发布）。

| 参数 | 默认值 | 含义 |
|---|---|---|
| `--url` | | 目标应用 URL（例如 `http://localhost:3000`） |
| `--config` | | 含 `ui` 段的 `divine.config.json` |
| `--username` | | 测试凭据的用户名/邮箱 |
| `--password` | | 测试凭据的密码 |
| `--max-routes` | `0` | 爬取路由上限（配置默认 30） |
| `--max-depth` | `0` | 爬取深度上限（配置默认 3） |
| `--headed` | 关闭 | 以有界面模式运行浏览器 |
| `--record-video` | 关闭 | 为生成的测试录制视频证据 |
| `--no-safe-mode` | 关闭 | 允许破坏性链接/操作（默认 safeMode 开启） |
| `--prd` | | Markdown PRD 文件，用于经工作区 LLM 做 PRD 驱动的计划 |
| `--discover-only` | 关闭 | 在发现与建图之后停止（跳过生成/执行） |

:::note
`--url`、`--config`、`--username`、`--password`、`--max-routes` 和 `--prd`
会直接生效。`--max-depth`、`--headed`、`--record-video` 和 `--no-safe-mode`
会被解析，但目前通过配置文件的 `ui` 段生效（`crawl.maxDepth`、`headed`、
`recordVideo`、`crawl.safeMode`）；为保证行为可靠，请在配置中设置它们。参见
[配置](/docs/reference/configuration/)。
:::

```bash
divine zero blackbox --url http://localhost:3000 \
  --username qa@example.com --password password123
divine zero blackbox --config divine.config.json --max-routes 30
```

退出码：每个阶段都成功时为 `0`，否则为 `1`。

### `divine test`

运行完整的配置驱动生命周期（分析、生成、启动、等待就绪、执行、报告）。

| 参数 | 默认值 | 含义 |
|---|---|---|
| `--config` | `divine.config.json` | 配置文件 |
| `--recreate-project` | 关闭 | 当 `publish.projectId` 过期且修复找不到匹配时，显式重建 Divine 项目（否则过期的绑定会让执行失败） |

退出码：成功 `0`，失败 `1`。

### `divine mcp`

在当前 Python 环境中提供 stdio MCP 服务器（与 npx 启动器启动的是同一个服务器）。

## 平台 CLI（`divine`，来自 `cli/`）

面向**运行中的 Divine 服务器**、包在 `kline-divine-sdk` REST 客户端之上的薄前端
（也可用 `python -m divine_cli.main` 运行）。API 出错时退出码非零，
因此可组合进 CI 流水线。

### 全局参数与环境变量

| 参数 | 环境变量回退 | 默认值 |
|---|---|---|
| `--api-url` | `DIVINE_API_URL` | `http://localhost:4000` |
| `--token` | `DIVINE_TOKEN` | |
| `--workspace` | `DIVINE_WORKSPACE_ID` | |

### `divine run`

为选中的一组测试用例触发一次执行。

| 参数 | 含义 |
|---|---|
| `--project <id>` | 项目 id（必需） |
| `--case <id>` | 测试用例 id，可重复（必需） |
| `--branch` | 该次执行的分支标签 |
| `--suite` | 测试集名称（在缺少 `--name` 时用作执行名称） |
| `--name` | 执行名称 |
| `--wait` | 阻塞直到执行结束 |

```bash
divine run --project prj_1 --case case_1 --case case_2 --branch main --wait
```

退出码：`0` 已排队（或在 `--wait` 下最终 PASSED），当被等待的执行以任何
非 PASSED 状态结束时为 `2`，API 出错时为 `1`。

### `divine cases list`

| 参数 | 默认值 | 含义 |
|---|---|---|
| `--limit` | `50` | 最多列出的测试用例数 |
| `--json` | 关闭 | 输出原始 JSON 而不是表格 |

### `divine mcp ls`

列出服务器上的 MCP 服务商及其状态。

| 参数 | 含义 |
|---|---|
| `--json` | 输出原始 JSON |

### `divine generate`

在本地分析项目并生成测试用例（不执行，也不需要服务器）。

| 参数 | 默认值 | 含义 |
|---|---|---|
| `--config` | `divine.config.json` | 配置文件路径 |

### `divine test`

完整本地生命周期：生成、启动、等待、执行、报告。

| 参数 | 含义 |
|---|---|
| `--config` | `divine.config.json` 的路径（默认 `divine.config.json`） |
| `--json` | 输出结构化 JSON 结果 |
| `--no-autostart` | 不启动目标，只等待其就绪 |
| `--publish` | 把结果发布到运行中的 Divine（REST 摄取） |
| `--enrich` | 增加 LLM 边界情况增强（确定性 mock） |

退出码：成功 `0`，生命周期失败 `2`，配置或 API 错误 `1`。
