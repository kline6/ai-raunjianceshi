# @kline/divine

[![M8ven Live Monitored](https://m8ven.ai/badge/mcp/kline-divine-1du7t4)](https://m8ven.ai/mcp/kline-divine-1du7t4)

一条命令即可在本地跑起自托管的 Divine 技术栈 —— Web 仪表盘 + SQLite
+ MCP —— 不需要 Docker。在执行 MCP 或运行测试之前，先在设置里配置并校验
你自己的 LLM；服务商密钥始终留在 Divine 内。

## 安装

```bash
npx -y @kline/divine onboard
```

Divine 从当前工作目录（`cwd`）读取按项目划分的上下文，所以请在你要测试的
项目根目录运行这条命令。

需要 [`uv`](https://docs.astral.sh/uv/)（按需准备 Python 3.12）；缺失时
`onboard` 会打印一行安装命令。

## 命令

| 命令 | 作用 |
|---------|--------------|
| `npx @kline/divine onboard` | 准备运行时（用内置 wheel 为每个项目创建 uv venv）、启动技术栈、签发本地 API key、接好你 IDE 的 MCP 配置 |
| `npx @kline/divine up` | 启动本地技术栈（幂等） |
| `npx @kline/divine down` | 停止它 |
| `npx @kline/divine status` | 技术栈在运行吗？（URL、版本、健康状态） |
| `npx @kline/divine settings` | 终端面板：生成/刷新 API key 并显示配置，不用浏览器 |
| `npx @kline/divine init` | 只接 MCP 配置 |

数据位于 `./.divine/`（SQLite 数据库、产物、日志、venv、凭证）。
API 只绑定 `127.0.0.1`。Web 仪表盘与 Divine 的 wheel 都打包在本包内
（约 3 MB）；首次运行只有 PyPI 依赖需要联网，之后可离线运行。

开发态覆盖（用本地构建的资产替代内置资产）：
`DIVINE_BUNDLE_WEB_DIST`、`DIVINE_BUNDLE_WHEELS_DIR` —— 由
仓库根目录的 `scripts/build-bundle-assets.sh` 生成。

本包是一个启动器。MCP 服务器本身是 `@kline/divine-mcp`
（未做改动，Docker/服务器安装也用它）。
