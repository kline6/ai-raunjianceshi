---
title: 发布说明
description: Divine 的每一个已发布版本及其变更——由 changelog 生成。
editUrl: false
---

整个 Divine 工作区共用一个版本。每次发布都会把启动器（`@kline/divine`）、
MCP 服务器（`@kline/divine-mcp`）、两个 SDK 与 CLI 一起打在同一个 `vX.Y.Z` 标签上。

当前版本：**0.12.0** · [releases](https://github.com/kline/divine/releases)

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

### [0.12.0](https://github.com/kline/divine/compare/v0.11.1...v0.12.0) (2026-09-14)


#### 新特性

* **api:** agent 对话中支持按请求覆盖模型 ([467fd2f](https://github.com/kline/divine/commit/467fd2faf69af2bd434575a78da1d9718dfb4ab5))
* **api:** 列出 chatgpt 或 code assist 账号可用的模型 ([502f7bf](https://github.com/kline/divine/commit/502f7bf360ece41de776fb620f435e498bbfb757))
* **cases,runner:** 测试用例快速失败执行、断言式步骤校验与容错式步骤删除 ([02fa9c6](https://github.com/kline/divine/commit/02fa9c67ea41cb022fbe1147cc5be32bc534bdc7))
* **core:** 内置 antigravity 的 oauth 客户端 ([6d828f7](https://github.com/kline/divine/commit/6d828f79e867bb18c93d5b3d13d326e6bac06b0e))
* **mcp:** 新增 kurir 集成桥接与依赖 ([cd0fcac](https://github.com/kline/divine/commit/cd0fcacd3381c205740e32fe17fcd140114206a1))
* **runs:** 截图为全分辨率图片提供灯箱查看 ([a453847](https://github.com/kline/divine/commit/a453847218618e49dd936d92f01a6fee71adf55a)), closes [#181](https://github.com/kline/divine/issues/181)
* **runs:** 批量执行、可选重跑对话框、实时进度追踪与执行浏览器体验（阶段 1 与阶段 2） ([dda9c8d](https://github.com/kline/divine/commit/dda9c8d778e0f5555f1fb8cf47b85d0203d2fe69))
* **runs:** 批量执行、实时进度体验与进行中用例的动态汇总 ([c696935](https://github.com/kline/divine/commit/c6969355c97a85d069e32b589d62aac84363b53c))
* **runs:** 改进执行体验、错误诊断、用例跳转与执行分页 ([8c16a02](https://github.com/kline/divine/commit/8c16a02b58226a6784d402e7023e6c9b191dfd5f))
* **runs:** 可选重跑对话框、中止步骤语义与 sqlite 计数器同步（阶段 2） ([d52215d](https://github.com/kline/divine/commit/d52215d8e3df8c2da6aa69b98e7da45739bccbbd))
* **web:** 选择 agent 面板使用的模型 ([b6fc0ae](https://github.com/kline/divine/commit/b6fc0ae78c97fd13e44032a33a324ed93722d82c))


#### 缺陷修复

* **agent:** 对齐 antigravity 的请求信封 ([e480d62](https://github.com/kline/divine/commit/e480d6281cfa825b7b7df0c46035fcb1f7e358a0))
* **agent:** 按后端期望发送 codex responses 请求 ([4d55261](https://github.com/kline/divine/commit/4d552612b02e84603a4b89d650d5c21713016592))
* **ci:** 修正 RunCaseExplorer 的 useEffect 依赖，并为 minio 改用 quay.io ([5e13860](https://github.com/kline/divine/commit/5e13860bd00db0433ff707f676ac73d9dc10d048))
* **ci:** 在版本下限中安装 Kurir 二进制 ([64f9abd](https://github.com/kline/divine/commit/64f9abd34d0f2192f1d855b5063eb42181491e2c))
* **ci:** 把 MinIO 镜像迁到公共 ECR ([9ed83ab](https://github.com/kline/divine/commit/9ed83ab47e0444ba563d051a812f7d87b78df10d))
* **ci:** 把 MinIO 镜像迁到公共 ECR ([baabb76](https://github.com/kline/divine/commit/baabb76eda47df224aa1b516f50fd8eef780868b))
* **ci:** 重试 dogfood 镜像的瞬时拉取失败 ([d1ff7a2](https://github.com/kline/divine/commit/d1ff7a2679627452650dd195a3f8842fb068fdf3))
* **ci:** 重试 dogfood 镜像的瞬时拉取失败 ([e9c7c0e](https://github.com/kline/divine/commit/e9c7c0e071a0bff2d69a2a61e6d68ebf9ea56f1d))
* **ci:** 稳定 MCP 与 M1c 冒烟任务 ([1729f7c](https://github.com/kline/divine/commit/1729f7c53c63e92582effbd3b0e94865da334b43))
* **ci:** 同步 pnpm 锁文件并放行 kurir 构建脚本 ([a08ac9e](https://github.com/kline/divine/commit/a08ac9e19d5c002a5380801ca85ba87d30e1aff9))
* **ci:** 同步 pnpm 锁文件并放行 kurir 构建脚本 ([92e50b8](https://github.com/kline/divine/commit/92e50b828b8532bc051c55ce720bc4d2b41f4719))
* **ci:** 解除发布 PR 校验的阻塞 ([e631ce6](https://github.com/kline/divine/commit/e631ce63a814e39d1657f69730011e4a956098f8))
* **ci:** 使用 MinIO 开发健康检查工具 ([1d62d31](https://github.com/kline/divine/commit/1d62d31efc22d3fd6a7ea068bbc75a1c69ea5143))
* **ci:** minio 与 mc 改用 quay.io 镜像仓库 ([1427f6d](https://github.com/kline/divine/commit/1427f6dc45eeea23bf189f9817a23ee92a54d19f))
* 补上审阅分支 diff 时发现的三个缺口 ([97a2e8b](https://github.com/kline/divine/commit/97a2e8b0091d7cea73fe6157b71714bfa485049e))
* **core:** 对齐 codex oauth 客户端已注册的流程 ([0339c34](https://github.com/kline/divine/commit/0339c340195e8e3355baa7cc944fa056f81e094c))
* **core:** 接入一个从未使用过的 antigravity 账号 ([705783f](https://github.com/kline/divine/commit/705783fdcda81be0818e0a14c162111886a8657d))
* **core:** 每个 code assist 产品都在其自身主机上接入 ([21ff3fb](https://github.com/kline/divine/commit/21ff3fb8e1f0b94cdddf93dfc25c5b5507a5304e))
* **mcp:** 为 kurir 增加工作区节点解析与 etxtbsy 重试 ([a90d043](https://github.com/kline/divine/commit/a90d043ec7ee57eef5ae5b9e947b616ee1c4c5b3))
* **mcp:** 为 kurir 增加工作区节点解析与 etxtbsy 重试 ([c697e10](https://github.com/kline/divine/commit/c697e100cfb88a3c31e746014ca0615b69df6f6f))
* **mcp:** 在 sync-python 中说明 lifecycle 的 UTC 时间戳同步 ([27ce333](https://github.com/kline/divine/commit/27ce333c1939f7fba4442f594317f56b85e73ddd))
* **runs:** 处理快速失败推进、租户隔离与 UI 状态方面的 PR 审阅意见 ([3baa4a3](https://github.com/kline/divine/commit/3baa4a312d5f203faf3cfe8a72730f7c2be42359))
* **runs:** 处理时区序列化与 SQLite 持久化方面的审阅意见 ([#176](https://github.com/kline/divine/issues/176)) ([575d429](https://github.com/kline/divine/commit/575d42903303ace2821fce72231dc9cca404507d))
* **runs:** 后续用例编辑不再影响已完成执行的历史不可变性 ([04a2ed1](https://github.com/kline/divine/commit/04a2ed177544385767a4be09886515ccbc8ea454))
* **runs:** 处理轮询、状态汇总、进度计数器与 schema 方面的审阅意见 ([9cfb3fb](https://github.com/kline/divine/commit/9cfb3fbab8a4638e9ff6c4f0cfb78ce542fa0eb6))
* **runs:** 修正测试执行的时区偏移 ([#176](https://github.com/kline/divine/issues/176)) ([1e1fcb5](https://github.com/kline/divine/commit/1e1fcb54c803d404cf1045ef5933961c73dd1fea))
* **runs:** 修正测试执行的时区偏移 ([#176](https://github.com/kline/divine/issues/176)) ([1687513](https://github.com/kline/divine/commit/168751320d9b5dcc3342c910cdc10093f4a13ebc))
* **tests:** 修正 test_runs_cancel_rerun 中的路由、CreateRunBody 载荷与状态码 ([6c0a361](https://github.com/kline/divine/commit/6c0a361de94b9149c3c7348caeb3747d6c2c8ede))
* **tests:** 修正 test_runs_cancel_rerun 中的非法关键字参数，并修掉 test_llm_config_repo 中的不稳定断言 ([7f13dd7](https://github.com/kline/divine/commit/7f13dd7f4a2889e4f883d209d8895f3ed5462ac0))
* **web:** 在 RunSummaryCard 中保留跳过步骤计数器与计划用例快照 ([a525794](https://github.com/kline/divine/commit/a525794122d6e608d04c1b4ff92dbc7143ea5ab4))
* **web:** 修正 eslint tsconfigRootDir 遇到路径含空格的问题 ([6ccf760](https://github.com/kline/divine/commit/6ccf7602d70be43b5327791d6bb1bfcbfc49396e))
* **web:** 对话被拒时展示服务器给出的原因 ([9e4b0ce](https://github.com/kline/divine/commit/9e4b0ce1e447385286b09d09b7419ed0dce2914c))


#### 性能改进

* **web:** 提问前先为模型列表建索引 ([da3968d](https://github.com/kline/divine/commit/da3968df87329f04204366c3f74afcd8b6361ae8))

### [0.11.1](https://github.com/kline/divine/compare/v0.11.0...v0.11.1) (2026-09-09)


#### 缺陷修复

* **agent:** 缺少 LLM 客户端时给出提示而非崩溃 ([c731f49](https://github.com/kline/divine/commit/c731f493f4bac1ee4858c950c72f5900c74f3b82))
* **npx:** 把 LLM 客户端安装进一体化包的 venv ([83ee80b](https://github.com/kline/divine/commit/83ee80ba5f0df6a99d8df69cc4bdcdcfc531b5ba))
* **npx:** Windows 上启动器退出后保持服务栈运行 ([a46e72c](https://github.com/kline/divine/commit/a46e72cad832df5e4f099b5df74e18b7102aaa79))

### [0.11.0](https://github.com/kline/divine/compare/v0.10.0...v0.11.0) (2026-09-08)


#### 新特性

* **agent-panel:** 展示前剥离内联工具调用 JSON ([6babc66](https://github.com/kline/divine/commit/6babc661b15e1d99a7f9d9d9c9abfe9ef39da7c6))
* **agent-panel:** 运行指示器、自动滚动与自动批准开关 ([edaaf55](https://github.com/kline/divine/commit/edaaf555109781898f0fc03fef1a64b63eaef776))
* **agent:** 工具批准按钮与可安全重载的对话历史 ([86700b8](https://github.com/kline/divine/commit/86700b84ac660cb8603667bbe94ca023852c8fc4))
* **agent:** 工具调用循环，使面板可以读取并编辑测试用例 ([9e8b525](https://github.com/kline/divine/commit/9e8b5259cba8b8cacd0794d00eead8d5f9db25af))
* **cases:** 可内联编辑的步骤页签，支持拖拽排序与结果徽标 ([97a07a2](https://github.com/kline/divine/commit/97a07a2f45d7d61883bf84a11f9e207e85b162ce))
* **dashboard:** 首次使用的引导清单与项目初始化 ([25583af](https://github.com/kline/divine/commit/25583af77ce1c5aa605ffaf293c4ae898510ab74))
* **docs-site:** 添加 google analytics 标签 ([65abb0e](https://github.com/kline/divine/commit/65abb0e50079630925f955421f538e11cc65cd15))
* **docs-site:** 为落地页添加 google analytics 标签 ([7ca025d](https://github.com/kline/divine/commit/7ca025de184de2c4fdb41b2c947ac60c7035c505))
* **docs-site:** 为落地页添加 google analytics 标签 ([06fc2f4](https://github.com/kline/divine/commit/06fc2f436ab1cdfb51a1dac8a185932fcfbf9deb))
* **docs-site:** 把 google analytics 标签移到文档站 ([64a6678](https://github.com/kline/divine/commit/64a6678d37ae707dc8432b9a3327efab03f852a3))
* **runs:** 为执行详情添加重跑与编辑用例入口 ([a1cc687](https://github.com/kline/divine/commit/a1cc687f1dfe5383d1ff09af9f486390b5a3d3b7))
* **web:** 添加 google analytics 标签 ([34dc274](https://github.com/kline/divine/commit/34dc2741b6269c9aef9cb6a212050f036bf7b43c))


#### 缺陷修复

* **agent-panel:** 通过不透明的 call_id 批准工具调用 ([30be1b6](https://github.com/kline/divine/commit/30be1b6e613033bdd09e94405d959e6ec4d79912))
* **agent:** 仅凭已记录的待处理调用才放行对话写入 ([5db0cd3](https://github.com/kline/divine/commit/5db0cd3661b4bcb1fc178ff6a60b019bf87ec586))
* **agent:** 避免部分 case.update_meta 清空未设置的字段 ([18a8c98](https://github.com/kline/divine/commit/18a8c98a4828f2f2b926df3be2067057b8c3df81))
* **api:** 批量替换步骤时接受动作为空的草稿步骤 ([58e40b9](https://github.com/kline/divine/commit/58e40b9a994563fcfaf5574d6535310d32e7d9b3))
* **api:** 追加时允许动作为空的草稿步骤，并放宽严格的代码校验 ([75ff199](https://github.com/kline/divine/commit/75ff199494af685352ddc75bddf22d1a80a91c44))
* **api:** 严格模式的零值校验要求真实动作步骤必须提供代码 ([f3bfb21](https://github.com/kline/divine/commit/f3bfb214b430aaecddd711cc084c075a776bd326))
* **api:** 用例以公开 id 引用时按内部 id 解析步骤 ([80fcd95](https://github.com/kline/divine/commit/80fcd95e1b6f1d11b0128a7ea3849af30176a545))
* **cases:** 新增步骤时先创建本地草稿，而不是直接请求 API ([01b0a41](https://github.com/kline/divine/commit/01b0a41aaf21b980738bdfb65144b1d2f8384c93))
* **cases:** 响应式批量操作栏与可拖拽的列表-详情分隔条 ([e457b87](https://github.com/kline/divine/commit/e457b8787890cc273aedf3950181b028f419de06))
* **ci:** 刷新 openapi 快照、去除工具解析的重复、去掉过期的 e2e 披露点击 ([6ca59bf](https://github.com/kline/divine/commit/6ca59bfaa25a675d402f4937832fb9d28a9d10a7))
* **dashboard:** 引导关闭状态按工作区隔离 ([e79221f](https://github.com/kline/divine/commit/e79221f46cd0fb56c15b432ffc54b6fb9d965233))
* **docs-site:** 使用文档站自己的 GA4 measurement id ([4f1017b](https://github.com/kline/divine/commit/4f1017bcb4b4753999fd44c27eca2fc5e289a403))
* **invites:** 把接受邀请绑定到受邀邮箱，堵住账号接管 ([6769bad](https://github.com/kline/divine/commit/6769badb3ede085046b02a02d838b9fb315fa1ba))
* **invites:** 只认领显式提供的占位凭据 ([ab5b119](https://github.com/kline/divine/commit/ab5b1194004d973466ce5e18d74b6137f222c675))


#### 杂项

* 把 release-please 收敛为单一工作区版本 ([e28741c](https://github.com/kline/divine/commit/e28741c6b86c048932d9aa3f613f811f78962c9e))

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
