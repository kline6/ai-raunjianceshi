# 变更日志

整个 Divine 工作区共用这一份变更日志。从 `0.11.0` 起，每个已发布的包 —— `@kline/divine`（启动器）、`@kline/divine-mcp`、`kline-divine-lifecycle`、`kline-divine-sdk`、`@kline/divine-sdk`、`kline-divine-cli` —— 共享一个版本号，并随同一个 `vX.Y.Z` 标签发布。条目保留其 `**scope:**` 前缀（`mcp`、`launcher`、`api`、`cli` 等），这样每次发布仍能看出哪些部分动了。

由 release-please 维护；不要手工编辑下面自动生成的发布小节。

<!-- release-please writes new releases directly under this line -->

## 历史里程碑（0.11 之前）

`0.11.0` 之前各包独立定版本。按包划分的细节保存在 git 标签里（`launcher-v*`、`mcp-v*`、`lifecycle-v*`、`tssdk-v*`、`pysdk-v*`、`cli-v*`），以及那些标签树中当时存在的各包 `CHANGELOG.md` 文件里。早于包级版本化的里程碑标签如下：

## 0.16.0 (2026-09-30)


### 新增

* **fixtures:** 合并 PR #247 的 fixture 上传路由、步骤编辑器 UI 与契约 (3b60199)
* **recorder,runner:** 录制器改进与测试 fixture 上传（关闭 #244、关闭 #245） (85498be)
* **recorder:** 自动中止清理、导航去重，以及跨 frame 的 iframe 断言（关闭 #245） (c424b50)
* **recorder:** 原生有头浏览器录制、步骤编辑、密码解析与动作合并（关闭 #234） (61a8dc4)
* **recorder:** 原生有头浏览器录制、步骤编辑、密码解析与动作合并（关闭 #234） (9ab520c)
* **runs:** 双阶段可视化证据，含元素高亮与灯箱导航器（关闭 #243） (ea162e2)
* **runs:** 双阶段可视化证据，含元素高亮与灯箱导航器（关闭 #243） (386b681)


### 修复

* **agent:** 工作区 LLM 未就绪时失败关闭（fail closed） (572248f)
* **agent:** 生成输出被截断时如实上报，而不是返回零条草稿 (d12c4e6)
* **ci:** 修复 web Dockerfile 的 pnpm 冻结 lockfile，并把 minio 切到 cgr.dev (163f797)
* **ci:** 修复 web Dockerfile 的 pnpm 冻结 lockfile，并把 minio 切到 cgr.dev (7badc7a)
* **ci:** 恢复 dogfood 启动与平台镜像构建 (d2668bf)
* **ci:** 恢复 MinIO 的公共 ECR 仓库地址，解决拉取 unauthorized 失败 (e023694)
* **ci:** 恢复 MinIO 的公共 ECR 仓库地址，解决拉取 unauthorized 失败 (65dfa0e)
* **ci:** 把 minio 镜像切到 chainguard 的公共 ECR 仓库 (532c3de)
* **docker:** 允许 docs-site 的 package.json 通过 dockerignore (2ce7056)
* **docker:** 复制 docs-site 的 package.json 并取消忽略，以满足 pnpm 冻结 lockfile (21a8d5e)
* **docker:** 把 MinIO 镜像仓库从 public.ecr.aws 切到 cgr.dev (2d452d2)
* **docker:** 取消忽略 docs-site/package.json，保持 pnpm lockfile 一致 (6ffd1df)
* **docker:** 取消忽略 docs-site/package.json，保持 pnpm lockfile 一致 (f8fce6b)
* **infra:** 移除 distroless minio 上失效的 curl 健康检查，并改在 minio-init 中等待 (69118f0)
* **infra:** 移除 distroless minio 上失效的 curl 健康检查，并改在 minio-init 中等待 (d063b48)
* **infra:** 对 CI 冒烟测试改用公共 ECR 的 MinIO 镜像并配 wget 健康检查 (c33a33e)
* **runs:** 处理跨 infra、db、schemas 与 web 的 PR 评审意见 (fcf8e5f)
* **web:** 窄屏下保持「所选用例」的操作可用 (a489543)
* **web:** 窄屏下保持「所选用例」的操作可用 (8ed372e)


### 回退

* **ci:** 让 PR 只限前端范围，不触发 docker 相关任务 (06d2aa0)

## 0.15.0 (2026-09-22)


### 新增

* **api-keys:** 允许 QA 自行签发与管理其密钥 (a3c2ee3)，关闭 #228
* **api:** 面向自托管与 VPS 部署的自适应安全 S3 流式网关（关闭 #221） (ed57183)
* **inbox:** 审计 + WS 通知 + 过期 UX + 真实聚合器（M1e-10） (6e43644)
* **invites:** 针对已有用户的站内邀请审批（M1e-9） (a2ceb0b)
* **profile:** 允许用户修改自己的名称 (7b1b55e)
* **profile:** 允许用户修改自己的名称 (6527756)，关闭 #227
* **web:** 新增测试集级选择、可折叠测试集与门禁开关的未设置态 (414d950)
* **web:** 工作区成员管理的完整 CRUD、实时同步与多工作区回退（关闭 #224） (42610a6)
* **web:** 工作区成员管理的完整 CRUD、实时同步与多工作区回退（关闭 #224） (ca08c59)


### 修复

* 处理关于 i18n、邀请状态守卫、审计日志与卡片页脚的评审意见 (7b26ef7)
* **agent:** 用空 except 兜住非 JSON 错误体的问题已处理（forgeguard） (544627c)
* **api:** 处理产物流式网关与存储边界加固的 PR 评审意见 (e31af04)
* **api:** 允许为零步骤用例创建执行，并让执行器把它们记为 SKIP (9369d68)
* **app:** workspaceId 过期时不再把零成员用户弹回 /login (371c70d)
* **ci:** 删除未使用的 import，用 invoke 路由的 docstring 刷新 openapi 快照 (84e46d1)
* **db:** 升级时自动迁移遗留 sqlite 列，并重试执行器锁 (205fae9)
* **db:** 升级时自动迁移遗留 sqlite 列，并重试执行器锁 (2f1bfe4)
* **e2e:** 冒烟测试中接受自适应网关的产物 URL 并校验下载 (29e2874)
* **infra:** 通过 web nginx 把 /capabilities 代理到 API (ddad4a7)
* **invites:** 处理 #219 的评审意见 (fa37c9d)
* **invites:** 修复本地环境漏掉的 Docker 构建中断 (02d4c47)
* **llm,mcp:** 强制连接不变量、规范化自定义端点、修复能力推送 (4556955)
* **profile:** 处理 divine 评审意见 —— 8 项 (9c37b04)
* **profile:** 变基到 main、解决 locale 冲突，并修复 lint/类型/mypy 问题 (63d2d09)
* **runner,web:** 优雅处理空测试步骤与零步骤用例 (2cf4a2d)
* **runner,web:** 优雅处理空测试步骤与零步骤用例 (3c6b015)
* **test:** 为已认证客户端覆写 current_active_user_optional，并修复审计日志的 metadata 字段 (af09838)
* **web:** 防止草稿步骤泄漏、幽灵 AI 诊断，以及测试用例与执行中的选择不同步 (cbf106d)
* **web:** 修复无缝回退导致的登出 bug、加固 403 处理，并集中工作区事件同步 (4306b84)

## 0.14.0 (2026-09-18)


### 新增

* **api:** 给聊天代理提供项目、测试集与执行工具 (8d4427e)，关闭 #197
* **db:** 新增批量项目查询与计数辅助方法 (18dca24)
* 扩展聊天代理工具，并新增面板折叠开关 (9039a92)
* **ui:** 新增可调整大小的面板、居中的折叠把手与悬停触发动画 (6b21b5d)
* **ui:** 为 Assistant Chat 侧栏新增开关与最小化控件 (fb54a43)，关闭 #198
* **ui:** 为 Assistant Chat 侧栏新增开关、最小化与可调整大小的控件 (bfb1e6b)
* **web:** 允许用户折叠助手聊天面板 (43cad00)，关闭 #198


### 修复

* **api:** 处理关于聊天代理执行与项目工具的评审意见 (0444a04)
* **api:** 在运行配置中把 preventSleep 默认值设为 false (5ec8840)，关闭 #208
* **llm:** 增强连接韧性、更明确的校验体验与实时状态同步 (1f45c35)
* **llm:** 增强连接韧性、更明确的校验体验与实时状态同步 (1f1ab18)
* **runs:** 让 preventSleep 在 API、执行器与 UI 中改为按需开启 (6a62d7a)
* **runs:** 对账被中断的执行、新增阻止休眠的唤醒锁，并打磨执行指标 (4165f44)
* **runs:** 对账被中断的执行、新增阻止休眠的唤醒锁，并打磨执行指标（Issue #191） (c859410)
* **ui:** 统一 PR 211 的 testid、恢复 w-[380px] 类，并新增头部折叠按钮 (8c726b2)
* **web:** 优化助手面板快捷键与展开时的滚动 (bb032d5)
* **web:** 把缺失的 preventSleep 视为关闭，并明确其作用范围 (33f2aad)，关闭 #208

## 0.13.0 (2026-09-17)


### 新增

* **cases,web:** 测试用例历史执行端点，以及产物审计一致性 (0357d30)
* **db:** 新增针对被中断与陈旧执行的对账方法 (f161241)
* **platform:** 用 LLM 就绪状态取代能力层级 (f72e1cc)
* **runner,mcp:** 高亮清理、supervisor 锁与会话回收 (fd2098a)
* **runner,repo:** 隔离本地开发数据目录，并安装本地 git 守卫钩子 (9a1e971)
* **runs:** 可配置的执行设置、录屏与浏览器预览 (6a3a57d)
* **web:** 为项目选择器新增「新建项目」与「重命名」操作，并加固角色校验 (2c4fc09)
* **web:** 可折叠侧栏打磨、登出修复、执行视图最小化 (4ed73c6)
* **web:** 可折叠侧栏打磨、登出修复、执行视图最小化 (19d87fa)
* **web:** 多截图灯箱画廊与内嵌视频播放弹窗 (25c193a)


### 修复

* **api:** 移除 API 启动时的执行对账，以保留进行中状态 (0985a86)
* **ci:** 处理 CI 失败与机器人复杂度告警 (47d92d4)
* **ci:** 给策略测试传 llm_ready=False，并让 lighthouse 软失败 (02b2aa0)
* 改进异常处理，并抽出可复用的横幅组件 (cbfecad)
* **platform:** 处理关于确定性执行与依赖注入的 PR 评审意见 (c490825)
* **platform:** 对账被中断的执行，并在执行失败时捕获错误 (7d82e19)
* **pre-commit:** 为 api_http 内置服务器的 mypy 钩子依赖补上 pypdf (50b0f66)
* **runner,api,web:** 处理 PR #200 的维护者评审意见 (902e432)
* **runner,web:** 修复 FG-DB-001 批量查询与 FG-ALG-002 搜索查询问题 (d932542)
* **runner:** 把缺陷钩子移到提交之后、修正 mypy 标注，并更新临时执行测试 (a8a19cd)
* **runs:** 优雅处理被中断的执行并允许重跑 (58ab68f)
* **web,runner:** 切换项目时清空执行右侧面板，并处理评审意见 (f482f52)
* **web:** 处理侧栏打磨评审意见 —— 项目选择器状态、无障碍名称、最小化公开 id (e7fe045)
* **web:** 为被中断的执行显示友好的错误状态并允许重跑 (4949a7a)

## 0.12.0 (2026-09-14)


### 新增

* **api:** 在代理聊天中支持按请求覆盖模型 (467fd2f)
* **api:** 列出 chatgpt 或 code assist 账号可用的模型 (502f7bf)
* **cases,runner:** 快速失败（fail-fast）的测试用例执行、更严格的步骤校验与更健壮的步骤删除 (02fa9c6)
* **core:** 内置 antigravity 的 oauth 客户端 (6d828f7)
* **mcp:** 新增 kurir 集成桥与依赖 (cd0fcac)
* **runs:** 为截图新增全分辨率图片灯箱 (a453847)，关闭 #181
* **runs:** 批量执行、选择性重跑对话框、实时进度跟踪与执行浏览器 UX（第 1、2 阶段） (dda9c8d)
* **runs:** 批量执行、UX 实时进度，以及进行中用例的动态汇总 (c696935)
* **runs:** 改进执行 UX、错误诊断、用例跳转与执行分页 (8c16a02)
* **runs:** 选择性重跑对话框、中止步骤语义与 sqlite 计数同步（第 2 阶段） (d52215d)
* **web:** 选择代理面板使用的模型 (b6fc0ae)


### 修复

* **agent:** 匹配 antigravity 的请求信封 (e480d62)
* **agent:** 按后端期望发送 codex responses 请求 (4d55261)
* **ci:** 修复 RunCaseExplorer 中的 useEffect 依赖，并对 minio 使用 quay.io (5e13860)
* **ci:** 在版本下限检查中安装 Kurir 二进制 (64f9abd)
* **ci:** 把 MinIO 镜像迁到公共 ECR (9ed83ab)
* **ci:** 把 MinIO 镜像迁到公共 ECR (baabb76)
* **ci:** 重试偶发的 dogfood 镜像拉取 (d1ff7a2)
* **ci:** 重试偶发的 dogfood 镜像拉取 (e9c7c0e)
* **ci:** 稳定 MCP 与 M1c 冒烟任务 (1729f7c)
* **ci:** 同步 pnpm lockfile，并允许 kurir 的构建脚本 (a08ac9e)
* **ci:** 同步 pnpm lockfile，并允许 kurir 的构建脚本 (92e50b8)
* **ci:** 解除 release PR 校验的阻塞 (e631ce6)
* **ci:** 使用 MinIO 开发版健康检查工具 (1d62d31)
* **ci:** 对 minio 与 mc 使用 quay.io 镜像仓库 (1427f6d)
* 补上评审分支 diff 时发现的三处缺口 (97a2e8b)
* **core:** 匹配 codex oauth 客户端注册的流程 (0339c34)
* **core:** 支持引导一个从未使用过的 antigravity 账号 (705783f)
* **core:** 在各自的主机上分别引导每个 code assist 产品 (21ff3fb)
* **mcp:** 为 kurir 增加工作区 node 解析与 etxtbsy 重试 (a90d043)
* **mcp:** 为 kurir 增加工作区 node 解析与 etxtbsy 重试 (c697e10)
* **mcp:** 在 sync-python 中注明 lifecycle 的 UTC 时间戳同步 (27ce333)
* **runs:** 处理关于快速失败推进、租户隔离与 UI 状态的 PR 评审意见 (3baa4a3)
* **runs:** 处理关于时区序列化与 SQLite 持久化的评审意见 (#176) (575d429)
* **runs:** 在后续用例编辑中保持已完成执行的历史不可变 (04a2ed1)
* **runs:** 处理关于轮询、状态汇总、进度计数与 schema 的评审意见 (9cfb3fb)
* **runs:** 修正测试执行的时区偏移 (#176) (1e1fcb5)
* **runs:** 修正测试执行的时区偏移 (#176) (1687513)
* **tests:** 修正 test_runs_cancel_rerun 中的路由、CreateRunBody 载荷与状态码 (6c0a361)
* **tests:** 修复 test_runs_cancel_rerun 中无效的关键字参数，并修复 test_llm_config_repo 中不稳定的断言 (7f13dd7)
* **web:** 在 RunSummaryCard 中保留跳过步骤计数与计划用例快照 (a525794)
* **web:** 修复 eslint tsconfigRootDir 在文件系统路径含空格时的问题 (6ccf760)
* **web:** 聊天被拒绝时展示服务端给出的原因 (9e4b0ce)


### 性能优化

* **web:** 提问前先给模型清单建索引 (da3968d)

## 0.11.1 (2026-09-09)


### 修复

* **agent:** 缺少 LLM 客户端时如实上报，而不是崩溃 (c731f49)
* **npx:** 把 LLM 客户端装进 bundle 的 venv (83ee80b)
* **npx:** Windows 上启动器退出后保持整套服务存活 (a46e72c)

## 0.11.0 (2026-09-08)


### 新增

* **agent-panel:** 展示前剔除内联的工具调用 JSON (6babc66)
* **agent-panel:** 工作指示器、自动滚动、自动批准开关 (edaaf55)
* **agent:** 工具批准按钮与可安全重载的聊天历史 (86700b8)
* **agent:** 工具调用循环，让面板能读取并编辑测试用例 (9e8b525)
* **cases:** 可内联编辑的步骤页签，支持拖拽排序与结果徽标 (97a07a2)
* **dashboard:** 首次运行引导清单与项目初始化 (25583af)
* **docs-site:** 新增 google analytics 标签 (65abb0e)
* **docs-site:** 为落地页新增 google analytics 标签 (7ca025d)
* **docs-site:** 为落地页新增 google analytics 标签 (06fc2f4)
* **docs-site:** 把 google analytics 标签移到文档站 (64a6678)
* **runs:** 在执行详情中新增重跑与编辑用例入口 (a1cc687)
* **web:** 新增 google analytics 标签 (34dc274)


### 修复

* **agent-panel:** 以不透明的 call_id 批准工具调用 (30be1b6)
* **agent:** 仅依据已记录的待批准调用授权聊天写操作 (5db0cd3)
* **agent:** 避免局部的 case.update_meta 清空未设置的字段 (18a8c98)
* **api:** 批量替换步骤时接受动作为空的草稿步骤 (58e40b9)
* **api:** 追加时允许动作为空的草稿步骤，并放宽严格的 code 校验 (75ff199)
* **api:** 严格零校验下要求真实动作步骤必须带 code (f3bfb21)
* **api:** 用例以内网 id 寻址时按内部 id 解析步骤 (80fcd95)
* **cases:** 新增步骤时先建本地草稿，不再直接打 API (01b0a41)
* **cases:** 响应式批量操作条与可拖拽的列表-详情分隔条 (e457b87)
* **ci:** 刷新 openapi 快照、去重工具解析逻辑、删除过时的 e2e 展开点击 (6ca59bf)
* **dashboard:** 引导清单的关闭状态按工作区隔离 (e79221f)
* **docs-site:** 使用文档站自己的 GA4 measurement id (4f1017b)
* **invites:** 把接受邀请绑定到被邀请的邮箱，堵住账号接管路径 (6769bad)
* **invites:** 只认领显式标注的占位凭证 (ab5b119)


### 杂项维护

* 把 release-please 收敛为单一工作区版本 (e28741c)

### v0.5.0-m1d — M1d — 手动 TCM 写入 + 集成（2026-05-31）

补全了手动测试用例管理的完整写入面：软删除/恢复、基于规则的缺陷自动归档、issue 跟踪器 + webhook 集成，以及前端写入 UI —— 全部确定性，不使用 LLM。自 ``v0.4.0-m1c`` 以来共 75 个提交；M1d-1..M1d-33 的每个验收框全绿。

- **后端写入** —— 带步骤校验与乐观并发的手动 TCM 写入；用例/测试集/项目/需求的软删除 + 恢复；测试集/项目/需求 CRUD；批量更新；临时执行快捷入口；手动缺陷 + 基于规则的自动归档/分类器；管理员审计日志；工作区设置。
- **集成** —— `IssueTrackerAdapter` 协议 + 注册表；Jira、GitHub、Linear、Slack；面向 GitHub/GitLab/Jira 的 webhook 接收器；静态加密（AES-GCM）的集成 CRUD。
- **前端** —— `<SplitGenerateButton>`、`<ManualCreateModal>`、`<CaseEditor>` 路由、内联步骤编辑器、批量操作条、`<Toaster>` + `undoToast`、可交互缺陷卡片、集成页、管理员审计日志表、工作区设置。
- **质量门禁** —— 自动缺陷 E2E、黄金路径 Playwright E2E + `m1d-e2e` 工作流、视觉回归规格 + 覆盖各数据界面的状态审计。

附注标签 ``v0.5.0-m1d``。

### v0.4.0-m1c — M1c — 执行器 + MCP 运行时完成（2026-05-29）

执行器 + MCP 运行时全链路打通。针对 docker-compose 栈端到端复现 ``create → enqueue → execute → stream → artifact`` 全流程。

- **packages/mcp** —— 通用异步 MCP 客户端（stdio / SSE / WS / 进程内）、连接池、注册表 + 路由表、健康监控、调用器、工作区会话数上限。
- **内置 MCP 服务商** —— `api-http-mcp`、`playwright-mcp`、`postgres-mcp`。
- **apps/runner** —— ARQ worker + 生命周期、步骤执行器、执行编排器、产物管道到 S3/MinIO。
- **apps/api** —— 带认证的 WebSocket 网关、`POST /runs` + 取消/重跑、持久化的执行步骤日志、预签名产物 URL。
- **apps/web** —— 基于实时 WS 流的执行详情页、MCP 服务商浏览器。
- **DoD 冒烟 E2E** —— `tests/e2e/test_m1c_smoke.py`。

定时 cron 执行推迟到 M1d。附注标签 ``v0.4.0-m1c``。

### v0.3.0-m1b — M1b — 前端只读部分完成

应用外壳、能力启动流程、只读界面（仪表盘、测试用例、执行、缺陷、需求、分析、集成、收件箱、审计）。

### v0.2.0-m1a — M1a — 后端基础 + 种子数据

FastAPI 应用、FastAPI-Users JWT 认证、能力解析器、覆盖 M1a 范围的读端点、完整的示例零售种子数据。

### v0.1.0-m0 — M0 — Monorepo 骨架

初始 monorepo 骨架（apps/、packages/、infra/、docs/、pre-commit）。
