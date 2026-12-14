# mcp-relay —— Divine MCP 服务器的 Streamable HTTP 前端

[![M8ven Live Monitored](https://m8ven.ai/badge/mcp/kline-divine-1du7t4)](https://m8ven.ai/mcp/kline-divine-1du7t4)

Divine 自己的 MCP 服务器（`@kline/divine-mcp`）**只说 stdio**。本镜像把它包在
[mcp-proxy](https://github.com/sparfenyuk/mcp-proxy) 之后，由后者通过 Streamable
HTTP 传输在 `/mcp` 上暴露同一批工具 —— 面向部署的文档在
[`docs/DEPLOYMENT.md` § 1.5](../docs/DEPLOYMENT.md)（反向代理与远程
MCP 访问），验收标准在
[`docs/ROADMAP.md` M4-33](../docs/ROADMAP.md)。

```
MCP client ──HTTPS──▶ reverse proxy ──▶ mcp-relay (:4044) ──stdio──▶ divine-mcp
                                                            │
                                                  http://api:4000
```

## 目录结构

| 路径 | 用途 |
|------|---------|
| `Dockerfile` | `node:22-bookworm-slim` + `python3`+`python3-pip`（Divine 需要 `PATH` 上有 ≥3.11）+ `playwright`+`requests`（pip，`--break-system-packages`）+ 通过 `playwright install --with-deps` 装的 Chromium + `mcp-proxy` + `@kline/divine-mcp` —— 黑盒 Playwright 工具需要浏览器栈预装：slim 版 python3 不带 pip/ensurepip，而运行时再装会漏掉 chromium 所需的操作系统库 |
| `../compose.deploy.yml` | 把 `mcp-relay` 服务接进部署栈 |

## 工作原理

- `mcp-proxy`（npm）监听 `:4044`，提供 `/mcp`（Streamable HTTP，
  上游协议 2024-11-05），并在 JSON-RPC HTTP ↔ stdio 帧之间做转换。
- 被拉起的子进程是全局安装的 `divine-mcp` 二进制；它
  **继承 relay 的环境变量**，因此 compose 提供的
  `DIVINE_API_URL` / `DIVINE_API_KEY` 能到达 Divine API。
- 客户端用 `X-API-Key: $MCP_RELAY_TOKEN`（`--apiKey`）认证。这个
  relay token 与 Divine API key **互相独立**：前者把守客户端 → relay，
  后者把守 relay → Divine API。
- `DIVINE_API_KEY` 与 `MCP_RELAY_TOKEN` 是必填的（compose 里用 `${VAR:?}`）；
  配置不全时 relay 不会启动。

## 运维注意事项

- **每个已连接客户端一个 stdio 子进程。** 有状态的 Streamable-HTTP 会话会在会话
  TTL 内保持子进程存活，因此 N 个并发远程代理 ≈ N 个 `divine-mcp` 进程。
- `mcp-proxy --streamEndpoint` 默认为 `/mcp`。
- `CMD` 使用 shell 形式，好让容器 shell 在运行时从环境里展开
  `${MCP_RELAY_TOKEN}`（exec 形式的 CMD 会把字面字符串原样传过去）。
