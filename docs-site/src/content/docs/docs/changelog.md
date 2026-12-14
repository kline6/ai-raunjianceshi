---
title: 发布说明
description: Divine 的每一个已发布版本及其变更——由 changelog 生成。
editUrl: false
---

整个 Divine 工作区共用一个版本。每次发布都会把启动器（`@kline/divine`）、
MCP 服务器（`@kline/divine-mcp`）、两个 SDK 与 CLI 一起打在同一个 `vX.Y.Z` 标签上。

当前版本：**0.12.0** · [releases](https://github.com/kline6/ai-raunjianceshi/releases)

整个 Divine 工作区只有一份 changelog。从 `0.11.0` 起，每个已发布的包——
`@kline/divine`（启动器）、`@kline/divine-mcp`、`kline-divine-lifecycle`、
`kline-divine-sdk`、`@kline/divine-sdk`、`kline-divine-cli`——共用同一个版本，
并随同一个 `vX.Y.Z` 标签发布。条目保留各自的 `**scope:**` 前缀
（`mcp`、`launcher`、`api`、`cli` 等），因此每次发布仍能看出哪些部分有变动。

由 release-please 维护；请勿手工编辑下方自动生成的发布段落。

<!-- release-please writes new releases directly under this line -->

### 历史里程碑（0.11 之前）

在 `0.11.0` 之前，每个包独立打版本。每个包的细节保存在 git 标签
（`launcher-v*`、`mcp-v*`、`lifecycle-v*`、`tssdk-v*`、`pysdk-v*`、`cli-v*`）
以及那些标签树中各包的 `CHANGELOG.md` 文件里。以下是早于按包分版时期的里程碑标签：

### 0.12.0 (2026-09-14)


#### 新特性

* **api:** agent 对话中支持按请求覆盖模型 (467fd2f)
* **api:** 列出 chatgpt 或 code assist 账号可用的模型 (502f7bf)
* **cases,runner:** 测试用例快速失败执行、断言式步骤校验与容错式步骤删除 (02fa9c6)
* **core:** 内置 antigravity 的 oauth 客户端 (6d828f7)
* **mcp:** 新增 kurir 集成桥接与依赖 (cd0fcac)
* **runs:** 截图为全分辨率图片提供灯箱查看 (a453847), closes #181
* **runs:** 批量执行、可选重跑对话框、实时进度追踪与执行浏览器体验（阶段 1 与阶段 2） (dda9c8d)
* **runs:** 批量执行、实时进度体验与进行中用例的动态汇总 (c696935)
* **runs:** 改进执行体验、错误诊断、用例跳转与执行分页 (8c16a02)
* **runs:** 可选重跑对话框、中止步骤语义与 sqlite 计数器同步（阶段 2） (d52215d)
* **web:** 选择 agent 面板使用的模型 (b6fc0ae)


#### 缺陷修复

* **agent:** 对齐 antigravity 的请求信封 (e480d62)
* **agent:** 按后端期望发送 codex responses 请求 (4d55261)
* **ci:** 修正 RunCaseExplorer 的 useEffect 依赖，并为 minio 改用 quay.io (5e13860)
* **ci:** 在版本下限中安装 Kurir 二进制 (64f9abd)
* **ci:** 把 MinIO 镜像迁到公共 ECR (9ed83ab)
* **ci:** 把 MinIO 镜像迁到公共 ECR (baabb76)
* **ci:** 重试 dogfood 镜像的瞬时拉取失败 (d1ff7a2)
* **ci:** 重试 dogfood 镜像的瞬时拉取失败 (e9c7c0e)
* **ci:** 稳定 MCP 与 M1c 冒烟任务 (1729f7c)
* **ci:** 同步 pnpm 锁文件并放行 kurir 构建脚本 (a08ac9e)
* **ci:** 同步 pnpm 锁文件并放行 kurir 构建脚本 (92e50b8)
* **ci:** 解除发布 PR 校验的阻塞 (e631ce6)
* **ci:** 使用 MinIO 开发健康检查工具 (1d62d31)
* **ci:** minio 与 mc 改用 quay.io 镜像仓库 (1427f6d)
* 补上审阅分支 diff 时发现的三个缺口 (97a2e8b)
* **core:** 对齐 codex oauth 客户端已注册的流程 (0339c34)
* **core:** 接入一个从未使用过的 antigravity 账号 (705783f)
* **core:** 每个 code assist 产品都在其自身主机上接入 (21ff3fb)
* **mcp:** 为 kurir 增加工作区节点解析与 etxtbsy 重试 (a90d043)
* **mcp:** 为 kurir 增加工作区节点解析与 etxtbsy 重试 (c697e10)
* **mcp:** 在 sync-python 中说明 lifecycle 的 UTC 时间戳同步 (27ce333)
* **runs:** 处理快速失败推进、租户隔离与 UI 状态方面的 PR 审阅意见 (3baa4a3)
* **runs:** 处理时区序列化与 SQLite 持久化方面的审阅意见 (#176) (575d429)
* **runs:** 后续用例编辑不再影响已完成执行的历史不可变性 (04a2ed1)
* **runs:** 处理轮询、状态汇总、进度计数器与 schema 方面的审阅意见 (9cfb3fb)
* **runs:** 修正测试执行的时区偏移 (#176) (1e1fcb5)
* **runs:** 修正测试执行的时区偏移 (#176) (1687513)
* **tests:** 修正 test_runs_cancel_rerun 中的路由、CreateRunBody 载荷与状态码 (6c0a361)
* **tests:** 修正 test_runs_cancel_rerun 中的非法关键字参数，并修掉 test_llm_config_repo 中的不稳定断言 (7f13dd7)
* **web:** 在 RunSummaryCard 中保留跳过步骤计数器与计划用例快照 (a525794)
* **web:** 修正 eslint tsconfigRootDir 遇到路径含空格的问题 (6ccf760)
* **web:** 对话被拒时展示服务器给出的原因 (9e4b0ce)


#### 性能改进

* **web:** 提问前先为模型列表建索引 (da3968d)

### 0.11.1 (2026-09-09)


#### 缺陷修复

* **agent:** 缺少 LLM 客户端时给出提示而非崩溃 (c731f49)
* **npx:** 把 LLM 客户端安装进一体化包的 venv (83ee80b)
* **npx:** Windows 上启动器退出后保持服务栈运行 (a46e72c)

### 0.11.0 (2026-09-08)


#### 新特性

* **agent-panel:** 展示前剥离内联工具调用 JSON (6babc66)
* **agent-panel:** 运行指示器、自动滚动与自动批准开关 (edaaf55)
* **agent:** 工具批准按钮与可安全重载的对话历史 (86700b8)
* **agent:** 工具调用循环，使面板可以读取并编辑测试用例 (9e8b525)
* **cases:** 可内联编辑的步骤页签，支持拖拽排序与结果徽标 (97a07a2)
* **dashboard:** 首次使用的引导清单与项目初始化 (25583af)
* **docs-site:** 添加 google analytics 标签 (65abb0e)
* **docs-site:** 为落地页添加 google analytics 标签 (7ca025d)
* **docs-site:** 为落地页添加 google analytics 标签 (06fc2f4)
* **docs-site:** 把 google analytics 标签移到文档站 (64a6678)
* **runs:** 为执行详情添加重跑与编辑用例入口 (a1cc687)
* **web:** 添加 google analytics 标签 (34dc274)


#### 缺陷修复

* **agent-panel:** 通过不透明的 call_id 批准工具调用 (30be1b6)
* **agent:** 仅凭已记录的待处理调用才放行对话写入 (5db0cd3)
* **agent:** 避免部分 case.update_meta 清空未设置的字段 (18a8c98)
* **api:** 批量替换步骤时接受动作为空的草稿步骤 (58e40b9)
* **api:** 追加时允许动作为空的草稿步骤，并放宽严格的代码校验 (75ff199)
* **api:** 严格模式的零值校验要求真实动作步骤必须提供代码 (f3bfb21)
* **api:** 用例以公开 id 引用时按内部 id 解析步骤 (80fcd95)
* **cases:** 新增步骤时先创建本地草稿，而不是直接请求 API (01b0a41)
* **cases:** 响应式批量操作栏与可拖拽的列表-详情分隔条 (e457b87)
* **ci:** 刷新 openapi 快照、去除工具解析的重复、去掉过期的 e2e 披露点击 (6ca59bf)
* **dashboard:** 引导关闭状态按工作区隔离 (e79221f)
* **docs-site:** 使用文档站自己的 GA4 measurement id (4f1017b)
* **invites:** 把接受邀请绑定到受邀邮箱，堵住账号接管 (6769bad)
* **invites:** 只认领显式提供的占位凭据 (ab5b119)


#### 杂项

* 把 release-please 收敛为单一工作区版本 (e28741c)

#### v0.5.0-m1d — M1d — 手工 TCM 写入与集成 (2026-05-31)

补齐完整的手工测试用例管理写入面、软删除与恢复、基于规则的缺陷自动登记、
issue 跟踪器与 webhook 集成，以及前端写入界面——全部确定性，不用 LLM。
自 ``v0.4.0-m1c`` 以来共 75 个提交；M1d-1..M1d-33 的每个验收项全部通过。

- **后端写入** —— 带步骤校验与乐观并发的手工 TCM 写入；用例/测试集/项目/
  需求 的软删除与恢复；测试集/项目/需求 CRUD；批量更新；临时执行快捷入口；
  手工缺陷记录与基于规则的自动登记/分类；管理审计日志；工作区设置。
- **集成** —— `IssueTrackerAdapter` 协议与注册表；Jira、GitHub、
  Linear、Slack；GitHub/GitLab/Jira 的 webhook 接收器；静息使用 AES-GCM 的集成 CRUD。
- **前端** —— `<SplitGenerateButton>`、`<ManualCreateModal>`、
  `<CaseEditor>` 路由、内联步骤编辑器、批量操作栏、`<Toaster>` +
  `undoToast`、交互式缺陷卡片、集成页、管理审计日志表、工作区设置。
- **质量门禁** —— 自动缺陷 E2E、黄金路径 Playwright E2E + `m1d-e2e`
  工作流、视觉回归规格与跨数据页面的状态审计。

标注标签 ``v0.5.0-m1d``。

#### v0.4.0-m1c — M1c — 执行器与 MCP 运行时完成 (2026-05-29)

执行器与 MCP 运行时已完全打通。在 docker-compose 服务栈上端到端复现了
``create → enqueue → execute → stream → artifact`` 的完整回路。

- **packages/mcp** —— 通用异步 MCP 客户端（stdio / SSE / WS / 进程内）、
  连接池、注册表与路由表、健康监控、调用器、工作区会话上限。
- **内置 MCP 服务商** —— `api-http-mcp`、`playwright-mcp`、`postgres-mcp`。
- **apps/runner** —— ARQ worker 与生命周期、步骤执行器、执行编排器、
  到 S3/MinIO 的产物管道。
- **apps/api** —— 带鉴权的 WebSocket 网关、`POST /runs` 与取消/重跑、
  持久化的执行步骤日志、预签名产物 URL。
- **apps/web** —— 基于实时 WS 流的执行详情页、MCP 服务商浏览器。
- **DoD 冒烟 E2E** —— `tests/e2e/test_m1c_smoke.py`。

定时 cron 执行推迟到 M1d。标注标签 ``v0.4.0-m1c``。

#### v0.3.0-m1b — M1b — 前端只读界面完成

应用外壳、能力启动、只读页面（仪表盘、测试用例、执行、缺陷、需求、
分析、集成、收件箱、审计）。

#### v0.2.0-m1a — M1a — 后端基础与种子数据

FastAPI 应用、FastAPI-Users JWT 鉴权、能力解析器、M1a 范围内的只读端点、
完整示例零售种子数据。

#### v0.1.0-m0 — M0 — Monorepo 骨架

初始 monorepo 骨架（apps/、packages/、infra/、docs/、pre-commit）。

---

*本页由 `docs-site/scripts/sync-changelog.mjs` 在每次构建时从 `CHANGELOG.md`
生成。请编辑 changelog（或让 release-please 写入），不要直接改本页。*
