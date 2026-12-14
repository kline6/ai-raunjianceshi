---
title: 本地一体包（一条命令）
description: 用一条命令在笔记本上跑起完整 Divine 平台——Web 仪表盘、SQLite 与 MCP 接线。
---

`@kline/divine` 在本地启动整个平台：Web 仪表盘、基于 SQLite 的
API、执行监督进程，以及你 IDE 的 MCP 配置——全部由一条命令
串起来。不需要 Docker、Postgres 或 S3。在启动 MCP 或执行之前，
请先配置并校验工作区 LLM。

```bash
npx @kline/divine onboard
```

这是想要仪表盘的个人开发者最推荐的方式。
如果你只需要智能体生成的测试、不想要 UI，
[单用 MCP 服务器](/docs/install/mcp-server/)更轻。若要带 Postgres 和
对象存储的团队服务器，请使用
[Docker Compose](/docs/install/docker/) 或 [Helm](/docs/install/kubernetes/)。

## 环境要求

- Node.js 18 或更高
- [`uv`](https://docs.astral.sh/uv/)——按需准备 Python 3.12 与
  每个项目独立的 virtualenv。若缺失，`onboard` 会打印安装
  单行命令后退出。

其余一切都在 npm 包内（约 3 MB：预构建的仪表盘加
Divine wheels）。只有首次运行需要联网从 PyPI 拉取 Python
依赖；此后整套服务可离线启动。

## `onboard` 做了什么

在你想要测试的项目根目录下运行：

```bash
npx @kline/divine onboard
```

1. **准备运行时**——通过 `uv` 用 Python 3.12 创建 `.divine/.venv`，
   并把内置的 Divine wheels 安装进去。
2. **初始化数据库**——在 `.divine/divine.db` 创建 SQLite schema。
3. **启动整套服务**——API 与 Web 仪表盘在 `http://127.0.0.1:4000`
   上（端口被占用时回退到 4001–4009），并启动一个
   执行排队中执行任务的监督进程。两者都只绑定到 `127.0.0.1`。
4. **签发本地 API key**——用生成的凭据创建一个超级管理员账号，
   保存在 `.divine/credentials.json`（权限 `600`）。
5. **接入你的 IDE**——写入 `divine.config.json`，并把 `divine`
   条目合并进你 IDE 的 MCP 配置（Claude Code、Cursor 或 Windsurf），
   指向本地 API 并使用刚签发的 key。

打开仪表盘，在 **Settings，然后 LLM** 下配置并校验 LLM。
然后重启 IDE、启动你的应用，并对智能体说：

> 测试我的应用：http://localhost:3000

智能体工作时，生成的测试用例、执行和产物证据（视频、截图、HAR、DOM）会出现在
仪表盘中。

## 命令

| 命令 | 作用 |
|---------|--------------|
| `divine onboard` | 完整安装 + 启动 + IDE 接线（幂等） |
| `divine up` | 启动本地服务栈（复用已准备好的一切） |
| `divine down` | 停止服务栈 |
| `divine init` | 只接 MCP 配置，不启动服务 |

常用参数：`--port <n>`（首选仪表盘端口）、
`--ide <claude-code|cursor|windsurf>`（跳过 IDE 探测）。

## 数据存放在哪里

一切都是按项目的，位于 `./.divine/` 下：

```
.divine/
├── divine.db          # SQLite database (cases, runs, results)
├── artifacts/          # run evidence: video, screenshots, HAR, DOM
├── logs/               # api.log, supervisor.log
├── .venv/              # Python runtime (uv-managed)
├── credentials.json    # local superadmin + API key (chmod 600)
└── pids.json           # running process ids + port
```

删除该目录即可完全重置该项目。

## 故障排查

- **仪表盘起不来**——检查 `.divine/logs/api.log`。该服务栈拒绝
  启动两次：`divine up` 会打印 `Already running` 并给出 URL。
- **找不到 `uv`**——安装它，然后重新运行：
  `curl -LsSf https://astral.sh/uv/install.sh | sh`
- **端口被占用**——`onboard`/`up` 会自动从 4000 向上寻找；传
  `--port` 指定你自己的端口。
- **未探测到 IDE**——服务栈仍会启动；之后可用
  `divine init --ide <claude-code|cursor|windsurf>` 接上配置。

## Monorepo 开发

在开发 Divine 本身？构建产物，并让启动器指向它们，
而不是内置副本：

```bash
scripts/build-bundle-assets.sh
DIVINE_BUNDLE_WEB_DIST=$PWD/dist/bundle/web \
DIVINE_BUNDLE_WHEELS_DIR=$PWD/dist/bundle/wheels \
node packages/divine-npx/bin/divine.js onboard
```
