# 变更日志

整个 Divine 工作区共用这一份变更日志。从 `0.11.0` 起，每个已发布的包 —— `@kline/divine`（启动器）、`@kline/divine-mcp`、`kline-divine-lifecycle`、`kline-divine-sdk`、`@kline/divine-sdk`、`kline-divine-cli` —— 共享一个版本号，并随同一个 `vX.Y.Z` 标签发布。条目保留其 `**scope:**` 前缀（`mcp`、`launcher`、`api`、`cli` 等），这样每次发布仍能看出哪些部分动了。

由 release-please 维护；不要手工编辑下面自动生成的发布小节。

<!-- release-please writes new releases directly under this line -->

## 历史里程碑（0.11 之前）

`0.11.0` 之前各包独立定版本。按包划分的细节保存在 git 标签里（`launcher-v*`、`mcp-v*`、`lifecycle-v*`、`tssdk-v*`、`pysdk-v*`、`cli-v*`），以及那些标签树中当时存在的各包 `CHANGELOG.md` 文件里。早于包级版本化的里程碑标签如下：

## [0.16.0](https://github.com/kline/divine/compare/v0.15.0...v0.16.0) (2026-09-30)


### 新增

* **fixtures:** 合并 PR [#247](https://github.com/kline/divine/issues/247) 的 fixture 上传路由、步骤编辑器 UI 与契约 ([3b60199](https://github.com/kline/divine/commit/3b601996ad2dabdca6d104abab0874cb48915621))
* **recorder,runner:** 录制器改进与测试 fixture 上传（关闭 [#244](https://github.com/kline/divine/issues/244)、关闭 [#245](https://github.com/kline/divine/issues/245)） ([85498be](https://github.com/kline/divine/commit/85498be9162f406e84dc6f4837f8ebb332606f61))
* **recorder:** 自动中止清理、导航去重，以及跨 frame 的 iframe 断言（关闭 [#245](https://github.com/kline/divine/issues/245)） ([c424b50](https://github.com/kline/divine/commit/c424b50cdbd5a71fa63308c89943a1ebf268b65e))
* **recorder:** 原生有头浏览器录制、步骤编辑、密码解析与动作合并（关闭 [#234](https://github.com/kline/divine/issues/234)） ([61a8dc4](https://github.com/kline/divine/commit/61a8dc44b015b51d98b4e92a301935db0ebed021))
* **recorder:** 原生有头浏览器录制、步骤编辑、密码解析与动作合并（关闭 [#234](https://github.com/kline/divine/issues/234)） ([9ab520c](https://github.com/kline/divine/commit/9ab520cdd5389422de8fdf190485e185f89c1a68))
* **runs:** 双阶段可视化证据，含元素高亮与灯箱导航器（关闭 [#243](https://github.com/kline/divine/issues/243)） ([ea162e2](https://github.com/kline/divine/commit/ea162e28b83a51356392bab675e1973c9ba9c4e4))
* **runs:** 双阶段可视化证据，含元素高亮与灯箱导航器（关闭 [#243](https://github.com/kline/divine/issues/243)） ([386b681](https://github.com/kline/divine/commit/386b681c2753d1aff8c05eb2db0b9a4863a12855))


### 修复

* **agent:** 工作区 LLM 未就绪时失败关闭（fail closed） ([572248f](https://github.com/kline/divine/commit/572248f839824b4b52469f8103f6e8d3d32b4690))
* **agent:** 生成输出被截断时如实上报，而不是返回零条草稿 ([d12c4e6](https://github.com/kline/divine/commit/d12c4e6698c7561b920254ca036866d16d70baae))
* **ci:** 修复 web Dockerfile 的 pnpm 冻结 lockfile，并把 minio 切到 cgr.dev ([163f797](https://github.com/kline/divine/commit/163f7970106b2859f07ba83867889739ec797803))
* **ci:** 修复 web Dockerfile 的 pnpm 冻结 lockfile，并把 minio 切到 cgr.dev ([7badc7a](https://github.com/kline/divine/commit/7badc7ad40a34ccac265fe80a83861d624f90f1d))
* **ci:** 恢复 dogfood 启动与平台镜像构建 ([d2668bf](https://github.com/kline/divine/commit/d2668bf75f64c815a5ce9c9872f3551a7ffde0e9))
* **ci:** 恢复 MinIO 的公共 ECR 仓库地址，解决拉取 unauthorized 失败 ([e023694](https://github.com/kline/divine/commit/e023694fdcbb2182bfec0b400837ce25d182fd96))
* **ci:** 恢复 MinIO 的公共 ECR 仓库地址，解决拉取 unauthorized 失败 ([65dfa0e](https://github.com/kline/divine/commit/65dfa0e27f2c20ca0d388bc4a048f3c5efb094a3))
* **ci:** 把 minio 镜像切到 chainguard 的公共 ECR 仓库 ([532c3de](https://github.com/kline/divine/commit/532c3dec911838e202c71a71de02f002177c5546))
* **docker:** 允许 docs-site 的 package.json 通过 dockerignore ([2ce7056](https://github.com/kline/divine/commit/2ce705689df1356326ac4471171c762ce2219e98))
* **docker:** 复制 docs-site 的 package.json 并取消忽略，以满足 pnpm 冻结 lockfile ([21a8d5e](https://github.com/kline/divine/commit/21a8d5e54cdae8b7943cb17468d87c370c56ce48))
* **docker:** 把 MinIO 镜像仓库从 public.ecr.aws 切到 cgr.dev ([2d452d2](https://github.com/kline/divine/commit/2d452d2d25efb96290e76d7fdd6d0a5f6d4a856a))
* **docker:** 取消忽略 docs-site/package.json，保持 pnpm lockfile 一致 ([6ffd1df](https://github.com/kline/divine/commit/6ffd1dfb249021920850a307c8f6b21dbf08d265))
* **docker:** 取消忽略 docs-site/package.json，保持 pnpm lockfile 一致 ([f8fce6b](https://github.com/kline/divine/commit/f8fce6b684c4a29845de4a0a3fdd776dfd05ad30))
* **infra:** 移除 distroless minio 上失效的 curl 健康检查，并改在 minio-init 中等待 ([69118f0](https://github.com/kline/divine/commit/69118f0771382dfd1e396339140f2d4ab0665c52))
* **infra:** 移除 distroless minio 上失效的 curl 健康检查，并改在 minio-init 中等待 ([d063b48](https://github.com/kline/divine/commit/d063b48d2625376212a0ce905c9550d0bdb14924))
* **infra:** 对 CI 冒烟测试改用公共 ECR 的 MinIO 镜像并配 wget 健康检查 ([c33a33e](https://github.com/kline/divine/commit/c33a33e39f1cf01b9981021715c57330045de109))
* **runs:** 处理跨 infra、db、schemas 与 web 的 PR 评审意见 ([fcf8e5f](https://github.com/kline/divine/commit/fcf8e5ffb14415bac9819f237df9117778fac474))
* **web:** 窄屏下保持「所选用例」的操作可用 ([a489543](https://github.com/kline/divine/commit/a489543f9c2f2b9328148767fd6e86cbfedf6eea))
* **web:** 窄屏下保持「所选用例」的操作可用 ([8ed372e](https://github.com/kline/divine/commit/8ed372e685c81dc282f7820845165ab3b959b447))


### 回退

* **ci:** 让 PR 只限前端范围，不触发 docker 相关任务 ([06d2aa0](https://github.com/kline/divine/commit/06d2aa064e8c478d96f1ee434c21ab20dcb2bba3))

## [0.15.0](https://github.com/kline/divine/compare/v0.14.0...v0.15.0) (2026-09-22)


### 新增

* **api-keys:** 允许 QA 自行签发与管理其密钥 ([a3c2ee3](https://github.com/kline/divine/commit/a3c2ee339363a3148e57ea550ef0893ee33d7b0c))，关闭 [#228](https://github.com/kline/divine/issues/228)
* **api:** 面向自托管与 VPS 部署的自适应安全 S3 流式网关（关闭 [#221](https://github.com/kline/divine/issues/221)） ([ed57183](https://github.com/kline/divine/commit/ed57183d60b11bb686c095ee02f4079b6bb40ecf))
* **inbox:** 审计 + WS 通知 + 过期 UX + 真实聚合器（M1e-10） ([6e43644](https://github.com/kline/divine/commit/6e436442868ed6bb5139cf648f5a3d4070207637))
* **invites:** 针对已有用户的站内邀请审批（M1e-9） ([a2ceb0b](https://github.com/kline/divine/commit/a2ceb0b7066e511b4e2366dc8800f1cbe45a000f))
* **profile:** 允许用户修改自己的名称 ([7b1b55e](https://github.com/kline/divine/commit/7b1b55ee34b306fe4dbb586cebd1877d6fe6e1f9))
* **profile:** 允许用户修改自己的名称 ([6527756](https://github.com/kline/divine/commit/652775654c64b59a3ba87e8d9d8274bc0454169c))，关闭 [#227](https://github.com/kline/divine/issues/227)
* **web:** 新增测试集级选择、可折叠测试集与门禁开关的未设置态 ([414d950](https://github.com/kline/divine/commit/414d9504d706c606395081fbad323d5b8f53b460))
* **web:** 工作区成员管理的完整 CRUD、实时同步与多工作区回退（关闭 [#224](https://github.com/kline/divine/issues/224)） ([42610a6](https://github.com/kline/divine/commit/42610a6158fe252baa1aedff6f73186def58c969))
* **web:** 工作区成员管理的完整 CRUD、实时同步与多工作区回退（关闭 [#224](https://github.com/kline/divine/issues/224)） ([ca08c59](https://github.com/kline/divine/commit/ca08c59702fd67280af9eace34c6c08adc5db103))


### 修复

* 处理关于 i18n、邀请状态守卫、审计日志与卡片页脚的评审意见 ([7b26ef7](https://github.com/kline/divine/commit/7b26ef7433221c1079dd2cac11570937a738955c))
* **agent:** 用空 except 兜住非 JSON 错误体的问题已处理（forgeguard） ([544627c](https://github.com/kline/divine/commit/544627c283138d042046b23a9eb4b014d0e25789))
* **api:** 处理产物流式网关与存储边界加固的 PR 评审意见 ([e31af04](https://github.com/kline/divine/commit/e31af04ed80ec38c38b105bc6afc4d31b8b80a3c))
* **api:** 允许为零步骤用例创建执行，并让执行器把它们记为 SKIP ([9369d68](https://github.com/kline/divine/commit/9369d68c91de296997c7aeec35fc5ac4dfc0166b))
* **app:** workspaceId 过期时不再把零成员用户弹回 /login ([371c70d](https://github.com/kline/divine/commit/371c70d2bf72165b3ae699f74e910a40cef00e5d))
* **ci:** 删除未使用的 import，用 invoke 路由的 docstring 刷新 openapi 快照 ([84e46d1](https://github.com/kline/divine/commit/84e46d17e44e2683d3836bd042bc226c589f8e8d))
* **db:** 升级时自动迁移遗留 sqlite 列，并重试执行器锁 ([205fae9](https://github.com/kline/divine/commit/205fae926e4044f47c3c8647fd71ac1554bc9dda))
* **db:** 升级时自动迁移遗留 sqlite 列，并重试执行器锁 ([2f1bfe4](https://github.com/kline/divine/commit/2f1bfe41c132776ffb62e6f12fd012d64331bd9c))
* **e2e:** 冒烟测试中接受自适应网关的产物 URL 并校验下载 ([29e2874](https://github.com/kline/divine/commit/29e287433aab74a9155a3ea0a934c297cc3741fd))
* **infra:** 通过 web nginx 把 /capabilities 代理到 API ([ddad4a7](https://github.com/kline/divine/commit/ddad4a72fb2a10bf1e2a8ad8a7932180d28359d6))
* **invites:** 处理 [#219](https://github.com/kline/divine/issues/219) 的评审意见 ([fa37c9d](https://github.com/kline/divine/commit/fa37c9d1b37d60660e506940a5bf240fba3a1992))
* **invites:** 修复本地环境漏掉的 Docker 构建中断 ([02d4c47](https://github.com/kline/divine/commit/02d4c47f5b197ef49f8e7c051b9a7177d6e9d9ee))
* **llm,mcp:** 强制连接不变量、规范化自定义端点、修复能力推送 ([4556955](https://github.com/kline/divine/commit/45569556fe93c41bba3df2ac883153254d48eb3f))
* **profile:** 处理 divine 评审意见 —— 8 项 ([9c37b04](https://github.com/kline/divine/commit/9c37b04e8692e15dad97c625c876d32d7cac5731))
* **profile:** 变基到 main、解决 locale 冲突，并修复 lint/类型/mypy 问题 ([63d2d09](https://github.com/kline/divine/commit/63d2d0936aa19927f3d8d9d2d20ecc38c0c37326))
* **runner,web:** 优雅处理空测试步骤与零步骤用例 ([2cf4a2d](https://github.com/kline/divine/commit/2cf4a2da3a84919124b00ffa8364284da0172994))
* **runner,web:** 优雅处理空测试步骤与零步骤用例 ([3c6b015](https://github.com/kline/divine/commit/3c6b015d947b09ae175a24a95ad8e6e0debb349d))
* **test:** 为已认证客户端覆写 current_active_user_optional，并修复审计日志的 metadata 字段 ([af09838](https://github.com/kline/divine/commit/af0983864b63e782eb680296834a1756b76ecf95))
* **web:** 防止草稿步骤泄漏、幽灵 AI 诊断，以及测试用例与执行中的选择不同步 ([cbf106d](https://github.com/kline/divine/commit/cbf106d7a651edbfd6fbe0de174c14afb05ff880))
* **web:** 修复无缝回退导致的登出 bug、加固 403 处理，并集中工作区事件同步 ([4306b84](https://github.com/kline/divine/commit/4306b84cf196abc483475c9bb8348e7930600d00))

## [0.14.0](https://github.com/kline/divine/compare/v0.13.0...v0.14.0) (2026-09-18)


### 新增

* **api:** 给聊天代理提供项目、测试集与执行工具 ([8d4427e](https://github.com/kline/divine/commit/8d4427ee647d5975a3faf3029296e87c18b99c2a))，关闭 [#197](https://github.com/kline/divine/issues/197)
* **db:** 新增批量项目查询与计数辅助方法 ([18dca24](https://github.com/kline/divine/commit/18dca240a93321de5201f4e4c016f085dad54996))
* 扩展聊天代理工具，并新增面板折叠开关 ([9039a92](https://github.com/kline/divine/commit/9039a92cb9e7ac89665a1d4c98cc057621dc6895))
* **ui:** 新增可调整大小的面板、居中的折叠把手与悬停触发动画 ([6b21b5d](https://github.com/kline/divine/commit/6b21b5dda030146cb7c759b1eb77c92b4bbe1b20))
* **ui:** 为 Assistant Chat 侧栏新增开关与最小化控件 ([fb54a43](https://github.com/kline/divine/commit/fb54a436879227831a7eea6a05d69fb6ad41c545))，关闭 [#198](https://github.com/kline/divine/issues/198)
* **ui:** 为 Assistant Chat 侧栏新增开关、最小化与可调整大小的控件 ([bfb1e6b](https://github.com/kline/divine/commit/bfb1e6ba96639b32b2ad647ce76b5cf83597586f))
* **web:** 允许用户折叠助手聊天面板 ([43cad00](https://github.com/kline/divine/commit/43cad009186038d6352fc4bcc761efdb441fbfb9))，关闭 [#198](https://github.com/kline/divine/issues/198)


### 修复

* **api:** 处理关于聊天代理执行与项目工具的评审意见 ([0444a04](https://github.com/kline/divine/commit/0444a049f3217736e3e7c628ac15e3d49ab54122))
* **api:** 在运行配置中把 preventSleep 默认值设为 false ([5ec8840](https://github.com/kline/divine/commit/5ec884082ae5cf19da68cb834c87a02f4dfdae6e))，关闭 [#208](https://github.com/kline/divine/issues/208)
* **llm:** 增强连接韧性、更明确的校验体验与实时状态同步 ([1f45c35](https://github.com/kline/divine/commit/1f45c356d1458eca384d83326eff7cd1bc740d4d))
* **llm:** 增强连接韧性、更明确的校验体验与实时状态同步 ([1f1ab18](https://github.com/kline/divine/commit/1f1ab18f076485aab29ed00c637af4a04df0f6c4))
* **runs:** 让 preventSleep 在 API、执行器与 UI 中改为按需开启 ([6a62d7a](https://github.com/kline/divine/commit/6a62d7a640daf83d3a2d3821d1b5a9ee43685b86))
* **runs:** 对账被中断的执行、新增阻止休眠的唤醒锁，并打磨执行指标 ([4165f44](https://github.com/kline/divine/commit/4165f44aee6f12b86113f0275c5c43ecb18ecadb))
* **runs:** 对账被中断的执行、新增阻止休眠的唤醒锁，并打磨执行指标（Issue [#191](https://github.com/kline/divine/issues/191)） ([c859410](https://github.com/kline/divine/commit/c85941006bea0aa5017beba1d4b0fe48382a3ff3))
* **ui:** 统一 PR 211 的 testid、恢复 w-[380px] 类，并新增头部折叠按钮 ([8c726b2](https://github.com/kline/divine/commit/8c726b2253a7a45461eb777f02e04c91a13c5aad))
* **web:** 优化助手面板快捷键与展开时的滚动 ([bb032d5](https://github.com/kline/divine/commit/bb032d56783e07c2a24e88e41ca7f5519dc1cf0a))
* **web:** 把缺失的 preventSleep 视为关闭，并明确其作用范围 ([33f2aad](https://github.com/kline/divine/commit/33f2aadc26bff34253b0ed7091749b7dd1b9a5da))，关闭 [#208](https://github.com/kline/divine/issues/208)

## [0.13.0](https://github.com/kline/divine/compare/v0.12.0...v0.13.0) (2026-09-17)


### 新增

* **cases,web:** 测试用例历史执行端点，以及产物审计一致性 ([0357d30](https://github.com/kline/divine/commit/0357d30da864f477ed881692a8f30da11395a8e5))
* **db:** 新增针对被中断与陈旧执行的对账方法 ([f161241](https://github.com/kline/divine/commit/f161241b252f1af52c99b526b1eb599a261577d1))
* **platform:** 用 LLM 就绪状态取代能力层级 ([f72e1cc](https://github.com/kline/divine/commit/f72e1cc48d63ac1670a5d2d17f752ba0faf14728))
* **runner,mcp:** 高亮清理、supervisor 锁与会话回收 ([fd2098a](https://github.com/kline/divine/commit/fd2098a488813a4abcd6d86feed81f3e876e63ff))
* **runner,repo:** 隔离本地开发数据目录，并安装本地 git 守卫钩子 ([9a1e971](https://github.com/kline/divine/commit/9a1e971f4882e81f3bce1ed21910980651a377c8))
* **runs:** 可配置的执行设置、录屏与浏览器预览 ([6a3a57d](https://github.com/kline/divine/commit/6a3a57d79f98e4ab8e135df225981382a6c73218))
* **web:** 为项目选择器新增「新建项目」与「重命名」操作，并加固角色校验 ([2c4fc09](https://github.com/kline/divine/commit/2c4fc095f8154cf4f34096c76adeff67564155e0))
* **web:** 可折叠侧栏打磨、登出修复、执行视图最小化 ([4ed73c6](https://github.com/kline/divine/commit/4ed73c6d65aec5b338ab5e7f24b5f9e2a160e09e))
* **web:** 可折叠侧栏打磨、登出修复、执行视图最小化 ([19d87fa](https://github.com/kline/divine/commit/19d87fa8c7e36efac40a242e436b56e907f09557))
* **web:** 多截图灯箱画廊与内嵌视频播放弹窗 ([25c193a](https://github.com/kline/divine/commit/25c193aa6d9504777e168ee706ef01975ec3c0f0))


### 修复

* **api:** 移除 API 启动时的执行对账，以保留进行中状态 ([0985a86](https://github.com/kline/divine/commit/0985a86f1756282c4605c57717800472422c4da5))
* **ci:** 处理 CI 失败与机器人复杂度告警 ([47d92d4](https://github.com/kline/divine/commit/47d92d477a2549a481239b0a23fabd792b431b82))
* **ci:** 给策略测试传 llm_ready=False，并让 lighthouse 软失败 ([02b2aa0](https://github.com/kline/divine/commit/02b2aa07f5cf93b52bd3d97a319826119e6b8206))
* 改进异常处理，并抽出可复用的横幅组件 ([cbfecad](https://github.com/kline/divine/commit/cbfecad77523df57b663937d5a7e298e9e8a5863))
* **platform:** 处理关于确定性执行与依赖注入的 PR 评审意见 ([c490825](https://github.com/kline/divine/commit/c490825973f4ec85d5ef373ca4b1865755e04fad))
* **platform:** 对账被中断的执行，并在执行失败时捕获错误 ([7d82e19](https://github.com/kline/divine/commit/7d82e19225d967b5fdf24cbb651855219125c951))
* **pre-commit:** 为 api_http 内置服务器的 mypy 钩子依赖补上 pypdf ([50b0f66](https://github.com/kline/divine/commit/50b0f66d8b2fbda51d5e1a9118afc6dd4ffaf611))
* **runner,api,web:** 处理 PR [#200](https://github.com/kline/divine/issues/200) 的维护者评审意见 ([902e432](https://github.com/kline/divine/commit/902e43245a2efa634e82ca24046b45ed2e749289))
* **runner,web:** 修复 FG-DB-001 批量查询与 FG-ALG-002 搜索查询问题 ([d932542](https://github.com/kline/divine/commit/d93254275d6e32cfa5e699fa9e6a658d3b46742d))
* **runner:** 把缺陷钩子移到提交之后、修正 mypy 标注，并更新临时执行测试 ([a8a19cd](https://github.com/kline/divine/commit/a8a19cd803a3ccb1ff3f94e24b3133835c4107e8))
* **runs:** 优雅处理被中断的执行并允许重跑 ([58ab68f](https://github.com/kline/divine/commit/58ab68ff06ff29baad2b5e4222e193a903cc5ab0))
* **web,runner:** 切换项目时清空执行右侧面板，并处理评审意见 ([f482f52](https://github.com/kline/divine/commit/f482f52a135c284596c50a1b0016ed7775b035a0))
* **web:** 处理侧栏打磨评审意见 —— 项目选择器状态、无障碍名称、最小化公开 id ([e7fe045](https://github.com/kline/divine/commit/e7fe04551b619c2b9467532c055ea782e15e18af))
* **web:** 为被中断的执行显示友好的错误状态并允许重跑 ([4949a7a](https://github.com/kline/divine/commit/4949a7aef30791e381716ece5617a2e1fd5e7c02))

## [0.12.0](https://github.com/kline/divine/compare/v0.11.1...v0.12.0) (2026-09-14)


### 新增

* **api:** 在代理聊天中支持按请求覆盖模型 ([467fd2f](https://github.com/kline/divine/commit/467fd2faf69af2bd434575a78da1d9718dfb4ab5))
* **api:** 列出 chatgpt 或 code assist 账号可用的模型 ([502f7bf](https://github.com/kline/divine/commit/502f7bf360ece41de776fb620f435e498bbfb757))
* **cases,runner:** 快速失败（fail-fast）的测试用例执行、更严格的步骤校验与更健壮的步骤删除 ([02fa9c6](https://github.com/kline/divine/commit/02fa9c67ea41cb022fbe1147cc5be32bc534bdc7))
* **core:** 内置 antigravity 的 oauth 客户端 ([6d828f7](https://github.com/kline/divine/commit/6d828f79e867bb18c93d5b3d13d326e6bac06b0e))
* **mcp:** 新增 kurir 集成桥与依赖 ([cd0fcac](https://github.com/kline/divine/commit/cd0fcacd3381c205740e32fe17fcd140114206a1))
* **runs:** 为截图新增全分辨率图片灯箱 ([a453847](https://github.com/kline/divine/commit/a453847218618e49dd936d92f01a6fee71adf55a))，关闭 [#181](https://github.com/kline/divine/issues/181)
* **runs:** 批量执行、选择性重跑对话框、实时进度跟踪与执行浏览器 UX（第 1、2 阶段） ([dda9c8d](https://github.com/kline/divine/commit/dda9c8d778e0f5555f1fb8cf47b85d0203d2fe69))
* **runs:** 批量执行、UX 实时进度，以及进行中用例的动态汇总 ([c696935](https://github.com/kline/divine/commit/c6969355c97a85d069e32b589d62aac84363b53c))
* **runs:** 改进执行 UX、错误诊断、用例跳转与执行分页 ([8c16a02](https://github.com/kline/divine/commit/8c16a02b58226a6784d402e7023e6c9b191dfd5f))
* **runs:** 选择性重跑对话框、中止步骤语义与 sqlite 计数同步（第 2 阶段） ([d52215d](https://github.com/kline/divine/commit/d52215d8e3df8c2da6aa69b98e7da45739bccbbd))
* **web:** 选择代理面板使用的模型 ([b6fc0ae](https://github.com/kline/divine/commit/b6fc0ae78c97fd13e44032a33a324ed93722d82c))


### 修复

* **agent:** 匹配 antigravity 的请求信封 ([e480d62](https://github.com/kline/divine/commit/e480d6281cfa825b7b7df0c46035fcb1f7e358a0))
* **agent:** 按后端期望发送 codex responses 请求 ([4d55261](https://github.com/kline/divine/commit/4d552612b02e84603a4b89d650d5c21713016592))
* **ci:** 修复 RunCaseExplorer 中的 useEffect 依赖，并对 minio 使用 quay.io ([5e13860](https://github.com/kline/divine/commit/5e13860bd00db0433ff707f676ac73d9dc10d048))
* **ci:** 在版本下限检查中安装 Kurir 二进制 ([64f9abd](https://github.com/kline/divine/commit/64f9abd34d0f2192f1d855b5063eb42181491e2c))
* **ci:** 把 MinIO 镜像迁到公共 ECR ([9ed83ab](https://github.com/kline/divine/commit/9ed83ab47e0444ba563d051a812f7d87b78df10d))
* **ci:** 把 MinIO 镜像迁到公共 ECR ([baabb76](https://github.com/kline/divine/commit/baabb76eda47df224aa1b516f50fd8eef780868b))
* **ci:** 重试偶发的 dogfood 镜像拉取 ([d1ff7a2](https://github.com/kline/divine/commit/d1ff7a2679627452650dd195a3f8842fb068fdf3))
* **ci:** 重试偶发的 dogfood 镜像拉取 ([e9c7c0e](https://github.com/kline/divine/commit/e9c7c0e071a0bff2d69a2a61e6d68ebf9ea56f1d))
* **ci:** 稳定 MCP 与 M1c 冒烟任务 ([1729f7c](https://github.com/kline/divine/commit/1729f7c53c63e92582effbd3b0e94865da334b43))
* **ci:** 同步 pnpm lockfile，并允许 kurir 的构建脚本 ([a08ac9e](https://github.com/kline/divine/commit/a08ac9e19d5c002a5380801ca85ba87d30e1aff9))
* **ci:** 同步 pnpm lockfile，并允许 kurir 的构建脚本 ([92e50b8](https://github.com/kline/divine/commit/92e50b828b8532bc051c55ce720bc4d2b41f4719))
* **ci:** 解除 release PR 校验的阻塞 ([e631ce6](https://github.com/kline/divine/commit/e631ce63a814e39d1657f69730011e4a956098f8))
* **ci:** 使用 MinIO 开发版健康检查工具 ([1d62d31](https://github.com/kline/divine/commit/1d62d31efc22d3fd6a7ea068bbc75a1c69ea5143))
* **ci:** 对 minio 与 mc 使用 quay.io 镜像仓库 ([1427f6d](https://github.com/kline/divine/commit/1427f6dc45eeea23bf189f9817a23ee92a54d19f))
* 补上评审分支 diff 时发现的三处缺口 ([97a2e8b](https://github.com/kline/divine/commit/97a2e8b0091d7cea73fe6157b71714bfa485049e))
* **core:** 匹配 codex oauth 客户端注册的流程 ([0339c34](https://github.com/kline/divine/commit/0339c340195e8e3355baa7cc944fa056f81e094c))
* **core:** 支持引导一个从未使用过的 antigravity 账号 ([705783f](https://github.com/kline/divine/commit/705783fdcda81be0818e0a14c162111886a8657d))
* **core:** 在各自的主机上分别引导每个 code assist 产品 ([21ff3fb](https://github.com/kline/divine/commit/21ff3fb8e1f0b94cdddf93dfc25c5b5507a5304e))
* **mcp:** 为 kurir 增加工作区 node 解析与 etxtbsy 重试 ([a90d043](https://github.com/kline/divine/commit/a90d043ec7ee57eef5ae5b9e947b616ee1c4c5b3))
* **mcp:** 为 kurir 增加工作区 node 解析与 etxtbsy 重试 ([c697e10](https://github.com/kline/divine/commit/c697e100cfb88a3c31e746014ca0615b69df6f6f))
* **mcp:** 在 sync-python 中注明 lifecycle 的 UTC 时间戳同步 ([27ce333](https://github.com/kline/divine/commit/27ce333c1939f7fba4442f594317f56b85e73ddd))
* **runs:** 处理关于快速失败推进、租户隔离与 UI 状态的 PR 评审意见 ([3baa4a3](https://github.com/kline/divine/commit/3baa4a312d5f203faf3cfe8a72730f7c2be42359))
* **runs:** 处理关于时区序列化与 SQLite 持久化的评审意见 ([#176](https://github.com/kline/divine/issues/176)) ([575d429](https://github.com/kline/divine/commit/575d42903303ace2821fce72231dc9cca404507d))
* **runs:** 在后续用例编辑中保持已完成执行的历史不可变 ([04a2ed1](https://github.com/kline/divine/commit/04a2ed177544385767a4be09886515ccbc8ea454))
* **runs:** 处理关于轮询、状态汇总、进度计数与 schema 的评审意见 ([9cfb3fb](https://github.com/kline/divine/commit/9cfb3fbab8a4638e9ff6c4f0cfb78ce542fa0eb6))
* **runs:** 修正测试执行的时区偏移 ([#176](https://github.com/kline/divine/issues/176)) ([1e1fcb5](https://github.com/kline/divine/commit/1e1fcb54c803d404cf1045ef5933961c73dd1fea))
* **runs:** 修正测试执行的时区偏移 ([#176](https://github.com/kline/divine/issues/176)) ([1687513](https://github.com/kline/divine/commit/168751320d9b5dcc3342c910cdc10093f4a13ebc))
* **tests:** 修正 test_runs_cancel_rerun 中的路由、CreateRunBody 载荷与状态码 ([6c0a361](https://github.com/kline/divine/commit/6c0a361de94b9149c3c7348caeb3747d6c2c8ede))
* **tests:** 修复 test_runs_cancel_rerun 中无效的关键字参数，并修复 test_llm_config_repo 中不稳定的断言 ([7f13dd7](https://github.com/kline/divine/commit/7f13dd7f4a2889e4f883d209d8895f3ed5462ac0))
* **web:** 在 RunSummaryCard 中保留跳过步骤计数与计划用例快照 ([a525794](https://github.com/kline/divine/commit/a525794122d6e608d04c1b4ff92dbc7143ea5ab4))
* **web:** 修复 eslint tsconfigRootDir 在文件系统路径含空格时的问题 ([6ccf760](https://github.com/kline/divine/commit/6ccf7602d70be43b5327791d6bb1bfcbfc49396e))
* **web:** 聊天被拒绝时展示服务端给出的原因 ([9e4b0ce](https://github.com/kline/divine/commit/9e4b0ce1e447385286b09d09b7419ed0dce2914c))


### 性能优化

* **web:** 提问前先给模型清单建索引 ([da3968d](https://github.com/kline/divine/commit/da3968df87329f04204366c3f74afcd8b6361ae8))

## [0.11.1](https://github.com/kline/divine/compare/v0.11.0...v0.11.1) (2026-09-09)


### 修复

* **agent:** 缺少 LLM 客户端时如实上报，而不是崩溃 ([c731f49](https://github.com/kline/divine/commit/c731f493f4bac1ee4858c950c72f5900c74f3b82))
* **npx:** 把 LLM 客户端装进 bundle 的 venv ([83ee80b](https://github.com/kline/divine/commit/83ee80ba5f0df6a99d8df69cc4bdcdcfc531b5ba))
* **npx:** Windows 上启动器退出后保持整套服务存活 ([a46e72c](https://github.com/kline/divine/commit/a46e72cad832df5e4f099b5df74e18b7102aaa79))

## [0.11.0](https://github.com/kline/divine/compare/v0.10.0...v0.11.0) (2026-09-08)


### 新增

* **agent-panel:** 展示前剔除内联的工具调用 JSON ([6babc66](https://github.com/kline/divine/commit/6babc661b15e1d99a7f9d9d9c9abfe9ef39da7c6))
* **agent-panel:** 工作指示器、自动滚动、自动批准开关 ([edaaf55](https://github.com/kline/divine/commit/edaaf555109781898f0fc03fef1a64b63eaef776))
* **agent:** 工具批准按钮与可安全重载的聊天历史 ([86700b8](https://github.com/kline/divine/commit/86700b84ac660cb8603667bbe94ca023852c8fc4))
* **agent:** 工具调用循环，让面板能读取并编辑测试用例 ([9e8b525](https://github.com/kline/divine/commit/9e8b5259cba8b8cacd0794d00eead8d5f9db25af))
* **cases:** 可内联编辑的步骤页签，支持拖拽排序与结果徽标 ([97a07a2](https://github.com/kline/divine/commit/97a07a2f45d7d61883bf84a11f9e207e85b162ce))
* **dashboard:** 首次运行引导清单与项目初始化 ([25583af](https://github.com/kline/divine/commit/25583af77ce1c5aa605ffaf293c4ae898510ab74))
* **docs-site:** 新增 google analytics 标签 ([65abb0e](https://github.com/kline/divine/commit/65abb0e50079630925f955421f538e11cc65cd15))
* **docs-site:** 为落地页新增 google analytics 标签 ([7ca025d](https://github.com/kline/divine/commit/7ca025de184de2c4fdb41b2c947ac60c7035c505))
* **docs-site:** 为落地页新增 google analytics 标签 ([06fc2f4](https://github.com/kline/divine/commit/06fc2f436ab1cdfb51a1dac8a185932fcfbf9deb))
* **docs-site:** 把 google analytics 标签移到文档站 ([64a6678](https://github.com/kline/divine/commit/64a6678d37ae707dc8432b9a3327efab03f852a3))
* **runs:** 在执行详情中新增重跑与编辑用例入口 ([a1cc687](https://github.com/kline/divine/commit/a1cc687f1dfe5383d1ff09af9f486390b5a3d3b7))
* **web:** 新增 google analytics 标签 ([34dc274](https://github.com/kline/divine/commit/34dc2741b6269c9aef9cb6a212050f036bf7b43c))


### 修复

* **agent-panel:** 以不透明的 call_id 批准工具调用 ([30be1b6](https://github.com/kline/divine/commit/30be1b6e613033bdd09e94405d959e6ec4d79912))
* **agent:** 仅依据已记录的待批准调用授权聊天写操作 ([5db0cd3](https://github.com/kline/divine/commit/5db0cd3661b4bcb1fc178ff6a60b019bf87ec586))
* **agent:** 避免局部的 case.update_meta 清空未设置的字段 ([18a8c98](https://github.com/kline/divine/commit/18a8c98a4828f2f2b926df3be2067057b8c3df81))
* **api:** 批量替换步骤时接受动作为空的草稿步骤 ([58e40b9](https://github.com/kline/divine/commit/58e40b9a994563fcfaf5574d6535310d32e7d9b3))
* **api:** 追加时允许动作为空的草稿步骤，并放宽严格的 code 校验 ([75ff199](https://github.com/kline/divine/commit/75ff199494af685352ddc75bddf22d1a80a91c44))
* **api:** 严格零校验下要求真实动作步骤必须带 code ([f3bfb21](https://github.com/kline/divine/commit/f3bfb214b430aaecddd711cc084c075a776bd326))
* **api:** 用例以内网 id 寻址时按内部 id 解析步骤 ([80fcd95](https://github.com/kline/divine/commit/80fcd95e1b6f1d11b0128a7ea3849af30176a545))
* **cases:** 新增步骤时先建本地草稿，不再直接打 API ([01b0a41](https://github.com/kline/divine/commit/01b0a41aaf21b980738bdfb65144b1d2f8384c93))
* **cases:** 响应式批量操作条与可拖拽的列表-详情分隔条 ([e457b87](https://github.com/kline/divine/commit/e457b8787890cc273aedf3950181b028f419de06))
* **ci:** 刷新 openapi 快照、去重工具解析逻辑、删除过时的 e2e 展开点击 ([6ca59bf](https://github.com/kline/divine/commit/6ca59bfaa25a675d402f4937832fb9d28a9d10a7))
* **dashboard:** 引导清单的关闭状态按工作区隔离 ([e79221f](https://github.com/kline/divine/commit/e79221f46cd0fb56c15b432ffc54b6fb9d965233))
* **docs-site:** 使用文档站自己的 GA4 measurement id ([4f1017b](https://github.com/kline/divine/commit/4f1017bcb4b4753999fd44c27eca2fc5e289a403))
* **invites:** 把接受邀请绑定到被邀请的邮箱，堵住账号接管路径 ([6769bad](https://github.com/kline/divine/commit/6769badb3ede085046b02a02d838b9fb315fa1ba))
* **invites:** 只认领显式标注的占位凭证 ([ab5b119](https://github.com/kline/divine/commit/ab5b1194004d973466ce5e18d74b6137f222c675))


### 杂项维护

* 把 release-please 收敛为单一工作区版本 ([e28741c](https://github.com/kline/divine/commit/e28741c6b86c048932d9aa3f613f811f78962c9e))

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
