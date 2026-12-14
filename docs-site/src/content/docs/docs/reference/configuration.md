---
title: 配置参考
description: divine.config.json 的每一个字段——auth、server、dependencies、publish 以及黑盒 ui 段——含类型与默认值。
---

`divine.config.json` 是测试生命周期的入口：一个纯 JSON 文件，告诉 Divine
要测什么、如何启动、如何鉴权以及把结果发布到哪里。MCP 服务器、
生命周期 CLI 和 `divine ci` 读的都是同一个文件。

创建它最快的方式是配置向导（`bootstrap_project` MCP 工具）或
`npx -y @kline/divine-mcp init`。本页面记录手工编辑所需的每一个字段。

## 顶层字段

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `mode` | string | **必需** | `backend` 或 `frontend`。决定分析器、生成器与执行器。 |
| `projectName` | string | `projectPath` 的目录名 | 用于报告与发布的显示名称。 |
| `projectPath` | string | `"."` | 项目检出路径，相对于配置文件。当 `analysisSource` 为 `repo` 时必须存在；无仓库来源时可省略。 |
| `baseUrl` | string | **必需** | 目标 base URL，例如 `http://localhost:4000`。当 `ui` 段提供 `targetUrl` 时，该值被用作回退。 |
| `apiBasePath` | string | `"/api"` | 追加到 `baseUrl` 的 API 前缀（仅后端）。 |
| `readyPath` | string | `/api/health`（后端）/ `/`（前端） | 执行前轮询的就绪探测路径。 |
| `port` | integer | 由 `baseUrl` 推导 | 目标端口；仅在 URL 未携带端口时设置。 |
| `scope` | string | `"codebase"` | `codebase`（全量测试）或 `diff`（只测变更）。 |
| `analysisSource` | string | `"repo"` | 测试发现来自哪里：`repo`（静态源码分析）、`openapi`（OpenAPI 规范，后端）、`postman`（Postman v2 collection，后端）、`crawl`（实时 DOM 爬取，前端）。带 `ui.mode: "blackbox"` 段的前端配置默认解析为 `blackbox`，除非显式指定。 |
| `openapiUrl` | string | `""` | `openapi.json` 的 URL 或路径（`analysisSource: openapi`）。 |
| `openapiFile` | string | `""` | 本地 OpenAPI 文件，相对于配置文件。 |
| `postmanFile` | string | `""` | 本地 Postman v2 collection，相对于配置文件。 |
| `testIds` | string[] | `[]` | 只执行这些测试用例 id；为空表示全部。 |
| `additionalInstruction` | string | `""` | 融入计划的自由文本指令。 |
| `enrich` | boolean | `false` | 对计划做 LLM 增强（可达时使用 Divine LLM 代理）。 |
| `prdFile` | string | `""` | Markdown 产品规格；设置且 LLM 桥可用时，计划会在确定性基线之上变为 PRD 驱动。 |
| `codegen` | string | `"auto"` | 前端代码生成策略：`auto`（先用确定性原型，其余由 LLM 补齐）、`llm`（每个前端测试主体都由 LLM 编写）、`deterministic`（仅用原型；未知用例直接失败）。 |
| `output` | string | `"divine-output"` | 生成的测试、报告与产物证据的输出目录，相对于配置文件。 |
| `testing` | object | 见下文 | 测试方法、层级与白盒框架。 |
| `auth` | object | 见下文 | 生成的测试如何对目标进行鉴权。 |
| `server` | object | 见下文 | Divine 如何启动与停止目标。 |
| `dependencies` | object[] | `[]` | 在目标之前启动的支撑服务。 |
| `publish` | object | 见下文 | 把结果发布到运行中的 Divine 服务器。 |
| `ui` | object | 不存在 | 黑盒 DOM 引擎设置（前端、无仓库）。 |

:::caution
无仓库的后端（`backend` 模式下 `analysisSource` 不是 `repo`）**必须**提供 API 契约：
设置 `openapiUrl`、`openapiFile` 或 `postmanFile` 之一，否则加载配置会失败。
仅靠「从 URL 做黑盒」不足以生成可靠的后端测试。
:::

## `testing`

声明测试者被允许观察到什么，以及测试触及的深度。参见
[黑盒、灰盒、白盒](/docs/concepts/testing-approaches/)。

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `approach` | string | `"auto"` | `auto`、`black-box`、`gray-box` 或 `white-box`。其他取值会导致配置加载失败。 |
| `level` | string | `"E2E"` | `UNIT`、`COMPONENT`、`INTEGRATION`、`SYSTEM` 或 `E2E`。 |
| `framework` | string | `""` | 白盒适配器：`pytest`、`vitest` 或 `jest`。为空表示从仓库探测。 |
| `coverageFile` | string | `""` | 要发布的覆盖率 JSON，相对于 `projectPath`。为空则使用适配器默认值（pytest 为 `coverage.json`，Vitest/Jest 为 `coverage/coverage-final.json`）。 |

当 `approach: "auto"` 时，取值由 `analysisSource` 解析：`repo` 得到 `GRAY_BOX`，
其它来源得到 `BLACK_BOX`。`white-box` 永远不会被推断——请显式设置，并参见
[白盒指南](/docs/guides/whitebox-testing/)。

```json
{
  "testing": {
    "approach": "white-box",
    "level": "UNIT",
    "framework": "pytest",
    "coverageFile": "coverage.json"
  }
}
```

## `auth`

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `type` | string | `"none"` | `none`、`bearer` 或 `basic`。 |
| `loginPath` | string | `"/api/auth/login"` | 用于获取令牌的登录端点（`bearer`）。 |
| `username` | string | `""` | 测试凭据的用户名/邮箱。 |
| `password` | string | `""` | 测试凭据的密码。 |
| `tokenField` | string | `"token"` | 登录响应中承载 bearer 令牌的 JSON 字段。 |
| `usernameField` | string | `"email"` | 用户名/邮箱的请求体键名。 |
| `passwordField` | string | `"password"` | 密码的请求体键名。 |

## `server`

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `autostart` | boolean | `true` | Divine 是否自行启动目标。 |
| `startCommand` | string | `""` | 启动目标的命令，例如 `npm run dev`。`autostart` 为 true 时必需（为空会抛出配置错误）。 |
| `cwd` | string | `"."` | 启动命令的工作目录，相对于 `projectPath`。 |
| `readyTimeoutSec` | integer | `60` | 等待就绪的最长秒数。 |
| `readyLogPattern` | string | `""` | 标记目标就绪的可选 stdout 子串/正则。 |
| `env` | object | `{}` | 为被启动进程附加的环境变量。 |
| `stopGraceSec` | integer | `5` | 拆除时终止进程前的宽限时间。 |

## `dependencies[]`

在主目标之前按顺序启动（并做就绪门禁）的支撑服务，执行结束后再拆除。
例如：前端执行做登录与 API 调用所需的后端。

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `name` | string | `cwd` 的目录名 | 日志中使用的标签。 |
| `startCommand` | string | **必需** | 启动该依赖的命令。 |
| `cwd` | string | `"."` | 工作目录，相对于配置文件。 |
| `baseUrl` | string | **必需** | 该依赖的 base URL。 |
| `readyPath` | string | `"/"` | 就绪探测路径。 |
| `port` | integer | 由 `baseUrl` 推导 | 依赖的端口。 |
| `readyTimeoutSec` | integer | `60` | 等待就绪的最长秒数。 |
| `readyLogPattern` | string | `""` | stdout 中可选的就绪标记。 |
| `env` | object | `{}` | 附加环境变量。 |
| `stopGraceSec` | integer | `5` | 拆除宽限时间。 |

## `publish`

把生命周期结果发布到运行中的 Divine 服务器（REST 摄取），使测试用例、
执行与产物证据进入 Web TCM。

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `enabled` | boolean | `false` | 开启发布。 |
| `apiUrl` | string | `"http://localhost:4000"` | Divine 服务器 URL。 |
| `token` | string | `""` | API 令牌。 |
| `workspaceId` | string | `""` | 目标工作区 id。 |
| `projectId` | string | `""` | 目标项目 id。一旦设置，发布会固定到该项目。 |
| `suiteName` | string | `""` | 要发布进的测试集。 |
| `recreateProject` | boolean | `false` | 显式选择加入：当配置的 `projectId` 已不存在且修复找不到匹配时，创建全新项目。也可通过 `resetProjectBinding` 键、`DIVINE_RECREATE_PROJECT=1` 环境变量或 `recreate_project` MCP 工具参数设置。不设置时，过期的绑定会让执行失败且不插入任何内容。 |

## `ui`（黑盒引擎）

配置从 URL 做无仓库前端测试。仅在 `mode: "frontend"` 时存在。参见
[黑盒测试指南](/docs/guides/blackbox-testing/)。

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `mode` | string | `"blackbox"` | 引擎模式标记。 |
| `targetUrl` | string | `""` | 要测试的应用 URL；回退到 `baseUrl`。 |
| `headed` | boolean | `false` | 以有界面模式运行浏览器。 |
| `recordVideo` | boolean | `true` | 为生成的测试录制视频证据。 |

### `ui.auth`

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `strategy` | string | `"form"` | 登录策略。 |
| `loginUrl` | string | `"/login"` | 登录页面的路由。 |
| `username` | string | `""` | 测试凭据的用户名/邮箱（回退到顶层 `auth`）。 |
| `password` | string | `""` | 测试凭据的密码。 |

### `ui.crawl`

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `maxDepth` | integer | `3` | BFS 爬取深度上限。 |
| `maxRoutes` | integer | `30` | 路由上限。 |
| `maxActionsPerPage` | integer | `20` | 每页分析的可交互元素上限。 |
| `include` | string[] | `[]` | 额外要访问的路由（适合爬取器无法跟随的纯 JS 导航）。 |
| `exclude` | string[] | `[]` | 要跳过的路由。 |
| `safeMode` | boolean | `true` | 跳过破坏性链接/操作（删除、登出、计费、支付类控件）。 |
| `ignoreTestIds` | boolean | `false` | 假装应用没有 `data-testid` 约定，从而让备用定位器的优先级得到检验。 |

### `ui.selectors`

登录探测失败时可选的手工覆盖项：定位器表达式或原生 CSS。

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `loginUsername` | string | `""` | 用户名字段定位器。 |
| `loginPassword` | string | `""` | 密码字段定位器。 |
| `loginSubmit` | string | `""` | 提交按钮定位器。 |

### `ui.testGeneration`

| 字段 | 类型 | 默认值 | 含义 |
|---|---|---|---|
| `includeSmoke` | boolean | `true` | 生成冒烟测试。 |
| `includeAuth` | boolean | `true` | 生成鉴权测试。 |
| `includeNavigation` | boolean | `true` | 生成导航测试。 |
| `includeForms` | boolean | `true` | 生成表单测试。 |
| `includeTables` | boolean | `true` | 生成列表/表格测试。 |
| `allowMutation` | boolean | `false` | 允许生成的测试提交已填写的表单（为安全起见默认关闭）。 |

## 完整带注释示例

```json
{
  "mode": "frontend",
  "projectName": "acme-web",
  "projectPath": ".",
  "baseUrl": "http://localhost:3000",
  "readyPath": "/",
  "scope": "codebase",
  "codegen": "auto",
  "prdFile": "docs/PRD.md",
  "output": "divine-output",

  "auth": {
    "type": "bearer",
    "loginPath": "/api/auth/login",
    "username": "qa@example.com",
    "password": "password123",
    "tokenField": "token",
    "usernameField": "email",
    "passwordField": "password"
  },

  "server": {
    "autostart": true,
    "startCommand": "npm run dev",
    "cwd": ".",
    "readyTimeoutSec": 60,
    "readyLogPattern": "ready in",
    "env": { "NODE_ENV": "test" },
    "stopGraceSec": 5
  },

  "dependencies": [
    {
      "name": "api",
      "startCommand": "npm run start:api",
      "cwd": "../api",
      "baseUrl": "http://localhost:4001",
      "readyPath": "/api/health",
      "readyTimeoutSec": 60
    }
  ],

  "ui": {
    "mode": "blackbox",
    "targetUrl": "http://localhost:3000",
    "auth": { "strategy": "form", "loginUrl": "/login", "username": "qa@example.com", "password": "password123" },
    "crawl": { "maxDepth": 3, "maxRoutes": 30, "safeMode": true },
    "selectors": { "loginUsername": "", "loginPassword": "", "loginSubmit": "" },
    "testGeneration": { "includeSmoke": true, "includeForms": true, "allowMutation": false },
    "headed": false,
    "recordVideo": true
  },

  "publish": {
    "enabled": true,
    "apiUrl": "http://localhost:4000",
    "workspaceId": "ws_1",
    "projectId": "",
    "suiteName": "acme-web blackbox"
  }
}
```

:::tip
没有仓库检出的后端示例只需要 `mode: "backend"`、`baseUrl`、
`analysisSource: "openapi"` 和 `openapiUrl`（或 `openapiFile` / `postmanFile`），
以及在目标已运行时加上 `server.autostart: false`。
:::
