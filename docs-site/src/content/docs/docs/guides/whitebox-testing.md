---
title: 用你自己的测试集做白盒测试
description: 通过 Divine 运行你仓库中已有的 pytest、Vitest 或 Jest 测试，并把它们的结果和覆盖率作为普通测试用例与执行发布出去。
---

白盒模式不生成测试。它**运行你已有的测试集**
——pytest、Vitest 或 Jest——并把每个原生测试作为一个测试用例发布，带上它的
结果、源码和归一化覆盖率，进入与生成的
黑盒、灰盒测试相同的 TCM。

这样你的单元与组件层就能与 E2E 层共享同一套仪表盘、可追溯性
矩阵和报告，无需重写任何东西，也无需更换执行器。

本地契约是 `divine.whitebox.v1`。

## 你需要什么

- 一个框架本身已经能跑通测试的代码仓库
- 以下参考适配器之一：**pytest**、**Vitest**、**Jest**
- 一个 Divine API key 和一个已通过验证的工作区 LLM

如果 `<repo>/.venv` 存在，pytest 适配器会用**那个**解释器运行你的测试，
这样它们才能导入你的依赖。只有在没有可用的项目解释器时，Divine 才会把 pytest
装进它自己的环境——它不会未经邀请就把包装进你的 venv。Node 适配器会调用
`npm exec`，从而解析你的 `node_modules`。

## 配置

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

`approach` 必须显式写成 `white-box`——它绝不会因为 Divine 能看到你的源码
就被推断出来。参见
[黑盒、灰盒、白盒](/docs/concepts/testing-approaches/)。

`framework` 可以省略；此时检测会回退到仓库自身的
信号：

| 检测依据 | 适配器 |
|---------------|---------|
| `pyproject.toml` 或 `pytest.ini` | `pytest` |
| `package.json` 中的 `vitest` | `vitest` |
| `package.json` 中的 `jest` | `jest` |

如果都不匹配，执行会以 `no white-box adapter detected; set
testing.framework to pytest, vitest, or jest` 失败，而不是靠猜。

## 运行它

从 CLI：

```bash
divine test --config divine.config.json
```

从 IDE 智能体，同一份配置驱动两个 MCP 工具：

| 工具 | 作用 |
|------|------|
| `whitebox_discover_tests` | 列出框架、将要运行的命令、发现的测试文件和覆盖率文件——不执行任何东西 |
| `whitebox_run_tests` | 执行它们并发布该次执行（无视配置强制 `approach: white-box`） |

发现（discovery）是安全的第一次调用：它会准确告诉你将会执行什么。

## 会发现什么

| 适配器 | 测试文件模式 | 默认覆盖率文件 |
|---------|--------------------|-----------------------|
| pytest | `test_*.py`、`*_test.py` | `coverage.json` |
| Vitest / Jest | `*.test.ts(x)`、`*.spec.ts(x)`、`*.test.js`、`*.spec.js` | `coverage/coverage-final.json` |

`.git`、`.venv`、`node_modules`、`dist`、`build` 和 `divine-output` 会被
跳过。每个目标都直接执行，不经过 shell。

设置 `testing.coverageFile` 可覆盖默认路径（相对路径按
`projectPath` 解析）。

## 什么会进入 Divine

- **每个原生测试目标一个测试用例**，以原生源码作为其
  自动化代码，因此代码可以在用例详情视图中直接阅读
- 每个用例和结果上都带 `testingApproach: WHITE_BOX`，以及 `testLevel`、`framework` 和 `strategyRef`
  ——用例列表可以按测试方式徽标筛选
- 一次带有逐测试结果的**执行**，与其他所有执行一样通过同一个
  `PublishSession` 发布
- 覆盖率 JSON 作为产物上传，其归一化摘要存储在
  该次执行上——coverage.py 和 Istanbul 两种形态都能识别

覆盖率阈值留在它该在的地方：你自己仓库的
配置中。Divine 只报告数字，不强制规定数字。

## 在一个项目中混用多种方式

没有什么能阻止一个项目同时容纳三种方式。一种常见划分：

- 来自现有 pytest 测试集的白盒 `UNIT` 用例
- 从仓库生成的灰盒 `INTEGRATION` / `E2E` 用例
- 针对预发布环境的黑盒 `E2E` 用例，导出为供签字确认的
  UAT 文档

它们共享一份可追溯性矩阵，而且每个用例都标明自己属于哪种方式，
因此覆盖率声明总能回溯到实际观测到的内容。
