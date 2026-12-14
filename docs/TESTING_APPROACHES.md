# 测试方法与 QA 思维

> **构建状态：已实现。** 生命周期、API、数据库、MCP 工具、发布路径与 Web UI 均支持本文档中的契约。

Divine 把测试方法与测试层级视为两个独立维度。
`BLACK_BOX`、`GRAY_BOX` 与 `WHITE_BOX` 描述测试者能观察到什么；
`UNIT`、`COMPONENT`、`INTEGRATION`、`SYSTEM` 与 `E2E` 描述测试范围。

## 选择

`testing.approach` 接受 `auto`、`black-box`、`gray-box` 或 `white-box`。

- `auto` + 仓库分析 → 解析为 `GRAY_BOX`。
- `auto` + OpenAPI、Postman、抓取或实时 UI 分析 → 解析为 `BLACK_BOX`。
- `WHITE_BOX` 必须显式指定，且需要兼容的本地测试服务商。
- 测试集可定义 `default_testing_approach`；测试用例可覆盖它。
- 测试用例的生效取值顺序为：用例覆盖 → 测试集默认 → `BLACK_BOX`。

这样既避免因源码可得就把每个测试悄悄变成黑盒测试，也避免因能访问仓库
就悄悄声称具备白盒覆盖。

## 风险导向策略

每次生成都会在执行前写出确定性的策略：

```text
divine-output/
└── backend|frontend/
    ├── standard_prd.json
    ├── divine_<mode>_test_strategy.json
    ├── divine_<mode>_test_plan.json
    ├── TC001_...
    ├── tmp/
    ├── tcm/
    └── reports/
```

不引入按方法区分的目录。每个测试用例与结果都携带
`testingApproach`、`testLevel`、`framework` 与 `strategyRef`。

策略记录访问信号、风险、失效模式、假设、判定依据（oracle）、
覆盖维度、排除项与 QA 检查。ZERO 以确定性方式创建基线。
LOCAL/CLOUD 可通过 `packages/agent` 富化草稿；必须先由人批准某个版本，
它才会成为项目已批准的策略。

这些 QA 检查落实产品的测试姿态：

- 质疑未明说的假设；
- 优先考虑影响与可能性，而非用例数量；
- 每个测试用例都必须有可观察的判定依据；
- 在相关处纳入负向、边界、权限、状态、并发、依赖、恢复与可访问性风险；
- 拒绝重复或脆弱的断言；
- 记录排除项与残余风险。

## 白盒服务商契约

本地契约为 `divine.whitebox.v1`。内置参考适配器：

- `pytest`；
- `vitest`；
- `jest`。

适配器发现原生测试文件、不经 shell 直接执行每个目标、
把原生源码复制到常规 `TCxxx` 输出中、归一化 coverage.py 或
Istanbul JSON，并通过既有的生命周期上报路径发布。
覆盖率阈值仍由仓库配置负责；Divine 不强加统一的百分比。

示例：

```json
{
  "mode": "backend",
  "projectName": "example",
  "projectPath": ".",
  "baseUrl": "http://localhost",
  "server": { "autostart": false },
  "testing": {
    "approach": "white-box",
    "level": "UNIT",
    "framework": "pytest",
    "coverageFile": "coverage.json"
  },
  "output": "divine-output"
}
```

用 `divine test --config divine.config.json` 运行。MCP 客户端可用同一份配置
调用 `whitebox_discover_tests` 与 `whitebox_run_tests`。

## 发布

既有的 `PublishSession` 仍是权威来源。它导入测试用例元数据与原生自动化
源码、流式传输结果、把覆盖率作为产物上传，并把归一化后的覆盖率摘要存到
执行上。Web UI 提供方法徽章与过滤器、用例覆盖设置、策略评审/批准、
原生代码以及执行覆盖率。
