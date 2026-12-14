---
title: 黑盒、灰盒、白盒
description: Divine 如何把"测试者能观测到什么"（黑盒、灰盒、白盒）与测试范围（单元到 E2E）区分开来，测试方式如何被解析，以及每种方式在生成与报告中改变了什么。
---

Divine 把**测试者能观测到什么**与**一个测试覆盖了系统多少**视为两个独立的
维度。把两者混为一谈，正是那句常见谎言的来源——"我们有仓库访问权限，
所以这些就是白盒测试"：有权访问并不等于能够观测。

| 维度 | 取值 |
|-----------|--------|
| 测试方式 | `BLACK_BOX`、`GRAY_BOX`、`WHITE_BOX` |
| 测试层级 | `UNIT`、`COMPONENT`、`INTEGRATION`、`SYSTEM`、`E2E` |

每个测试用例和每条结果都携带 `testingApproach`、`testLevel`、
`framework` 和 `strategyRef`，因此报告永远不必猜自己看的是哪一种。Web UI 会在
测试用例列表上显示测试方式徽标与筛选器。

## 每种方式在这里的含义

### 黑盒 —— 驱动运行中的应用，不接触源码

你只有一个 URL 和测试凭据，甚至可能完全没有代码仓库。爬虫从 DOM 中发现
路由、表单和鉴权流程，生成的 Playwright 测试只断言用户能够观测到的内容。

适用于预发布环境、第三方或遗留应用，以及源码被有意排除在范围之外的
验收测试。

→ [基于 URL 的黑盒测试](/docs/guides/blackbox-testing/)

### 灰盒 —— 阅读源码，但仍通过外部接缝测试

这是 Divine 分析代码仓库时的默认方式。Divine 读取你的路由、
处理器、模型和页面，以判断**什么值得测、风险在哪里**，随后仍然通过系统的公开接缝
驱动它：HTTP 请求、DOM、数据库。内部实现用于指导计划，而不是充当判定依据。

这就是常规智能体工作流背后的方式——`analyze_project` →
`generate_backend_tests` / `generate_frontend_tests` → `run_*`。

→ [从 IDE 智能体发起测试](/docs/guides/agent-workflow/)

### 白盒 —— 运行仓库自带的测试

Divine 通过框架适配器执行仓库中已有的单元测试和组件测试，
并把它们的结果和覆盖率归一化为与其他测试相同的测试用例、执行和产物证据。
Divine 不编写这些测试，也不强制规定覆盖率百分比；它负责发现、
执行并报告它们。

→ [用你自己的测试集做白盒测试](/docs/guides/whitebox-testing/)

## 测试方式如何选择

`divine.config.json` 中的 `testing.approach` 接受 `auto`、`black-box`、
`gray-box` 或 `white-box`。

使用 `auto`（默认值）时，解析结果跟随**分析来源**：

| 分析来源 | `auto` 解析为 |
|-----------------|--------------------|
| `repo`（默认） | `GRAY_BOX` |
| `openapi`、`postman`、`blackbox` / 爬取、实时 UI | `BLACK_BOX` |

`WHITE_BOX` 永远不会被推断出来——它必须显式指定，并且要求存在兼容的
本地测试框架。这种不对称是有意为之：源码可用性不得悄悄把每个测试都升级为
"白盒"，仓库访问权限也不得悄悄声称测试拥有它们实际并不具备的覆盖率。

对于已存储的测试用例，优先级为：**测试用例级覆盖 → 测试集默认值 →
`BLACK_BOX`**。

```json
{
  "mode": "backend",
  "testing": {
    "approach": "gray-box",
    "level": "INTEGRATION"
  }
}
```

完整配置块参见 [`divine.config.json`](/docs/reference/configuration/#testing)。

## 每次生成背后的风险策略

无论采用哪种方式，生成过程都会在真正执行任何东西之前，把一份确定性的策略文件
写在计划旁边：

```text
divine-output/
└── backend|frontend/
    ├── standard_prd.json
    ├── divine_<mode>_test_strategy.json
    ├── divine_<mode>_test_plan.json
    └── ...
```

该策略记录访问信号、风险与失败模式、假设、
判定依据（oracle）、覆盖维度、排除项以及 QA 检查——并且每项风险都会标明
推荐的测试方式。已通过验证的工作区 LLM 可以对其进行丰富，但须由人批准某一版本
之后，它才会成为该项目获批的策略。

这些 QA 检查固化了生成的测试集必须遵循的姿态：质疑
未说明的假设、重影响而非用例数量、要求每个用例都有可观测的
判定依据、在相关时覆盖负向、边界、权限、状态、并发、
依赖、恢复与可访问性风险、拒绝重复
或脆弱的断言，并记录哪些内容被排除、还残留什么风险。

## 如何选择

| 场景 | 测试方式 |
|-----------|----------|
| 没有代码仓库，只有 URL 和凭据 | 黑盒 |
| 你拥有仓库，并希望在重构后依然存活的 E2E/API 覆盖 | 灰盒 |
| 你已有 pytest / Vitest / Jest 测试集，希望带覆盖率纳入 TCM | 白盒 |
| 与客户做验收签字 | 黑盒，导出为 [UAT 文档](/docs/concepts/evidence/) |
