---
title: 使用 GitHub Action 做 CI
description: 在 GitHub Actions 中运行 Divine、用退出码门禁合并，并获得一条会自我更新的 PR 评论，内含每个失败的摘录。
---

Divine GitHub Action 在 CI 中运行你的测试集，并把结果
——含每个坏用例的失败摘录——作为一条会自我更新的评论发布在
拉取请求上。该任务的退出码驱动合并门禁。其底层是一个复合 action，负责准备
Node 与 Python 并运行
`npx -y @kline/divine-mcp ci`，也就是你的 IDE 智能体通过
`run_tests` 运行的同一套生命周期。

## 完整工作流示例

你自己启动应用；该 action 只负责运行测试并报告。

```yaml
name: divine
on: pull_request
permissions:
  pull-requests: write   # required for the PR comment
jobs:
  e2e:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: npm ci
      - run: npm run start &          # your app, your responsibility
      - run: npx wait-on http://localhost:3000
      - uses: kline/divine-action@v1
        with:
          config: divine.config.json
          api-url: ${{ vars.DIVINE_API_URL }}
          api-key: ${{ secrets.DIVINE_API_KEY }}
```

该 action 会准备 Node 22 与 Python 3.12，把输入导出为
`DIVINE_API_URL`、`DIVINE_API_KEY` 和 `GITHUB_TOKEN`，并针对你指定的配置
运行测试集。`divine.config.json` 里该放什么，参见
[配置参考](/docs/reference/configuration/)。

## 输入

| 输入 | 默认值 | 说明 |
|-------|---------|-------------|
| `config` | `divine.config.json` | Divine 配置的路径 |
| `api-url` | `""` | Divine 服务器 URL。留空表示纯 CI，不使用服务器 |
| `api-key` | `""` | Divine API key。请存为仓库 secret |

## 退出码：合并门禁

| 退出码 | 含义 | 效果 |
|------|---------|--------|
| `0` | 全部测试通过 | 任务绿色，允许合并 |
| `1` | 至少一个测试失败 | 任务红色，阻断合并 |
| `2` | 基础设施错误：测试运行前的准备、配置或解释器失败 | 任务红色，应排查工作流而非应用 |

退出码 `2` 区分了"应用坏了"与"CI 本身坏了"：缺少 Python 解释器、配置有误，
或生命周期失败导致完全没有产生测试结果。为该任务设置一个必需状态检查，
就是你需要的全部分支保护。

## PR 评论

每个 PR 一条评论，就地更新。渲染器会嵌入一个隐藏标记
（`<!-- divine-report -->`），发布器据此找到并更新
已有的评论而不是新发一条，因此重跑永远不会刷屏
讨论串。

评论包含：

- 一个标题行，含通过数量、通过或失败图标以及耗时。
- 一张每个用例一行的表格：标题、状态、产物证据链接（在配置了
  服务器时）。
- 一个折叠的 **Failure detail** 小节，含每个失败用例的摘录：
  失败的步骤、错误，以及裁剪后的 DOM、控制台和网络
  上下文，预算为每个用例 1500 字节。
- 当设置了 `api-url` 时，一条指向你 Divine 服务器上的完整报告和录像的链接。

:::tip
1500 字节的摘录是 `get_failure_context` 返回给智能体的同一个信息包
的简短版本，后者的预算是 8 KB。当评论不足以诊断时，
在本地运行测试集并拉取完整信息包。参见[失败上下文](/docs/guides/failure-context/)。
:::

## 用 --dry-run 本地预览

你可以在本地运行与 CI 完全相同的入口点，并打印评论的 markdown
而不是发布它：

```bash
npx -y @kline/divine-mcp ci --config divine.config.json --dry-run
```

`ci` 之后的一切都会原样传递给 CI 运行器，因此 `--config`
和 `--dry-run` 在工作流中与在你笔记本上的行为完全一致。
退出码仍然反映执行结果，这也让它很适合用在推送前
钩子里。`ci` 子命令与其他 CLI 内容一起记录在
[CLI 参考](/docs/reference/cli/)中。

## 纯 CI 模式：不使用服务器

把 `api-url` 和 `api-key` 留空，测试集就完全在
该任务内运行。评论仍会渲染通过/失败表格和每个失败的摘录；
你失去的是产物证据链接和仪表盘链接，因为录像和
截图没有服务器可存放。

配置了服务器后，每次 CI 执行还会把测试用例、执行和录像
证据发布到 Web TCM，因此 CI 失败可以与来自 IDE 智能体的执行一起，
带着完整产物证据被评审。闭环的另一侧参见
[智能体工作流](/docs/guides/agent-workflow/)。

## 说明与故障排查

- 必须设置 `permissions: pull-requests: write`。内置的
  `GITHUB_TOKEN` 需要它才能发布和更新评论。
- 启动并让你的应用就绪（`npm run start &` 加上 `npx wait-on`）是
  你的责任。如果测试开始时应用尚未启动，视生命周期推进到哪一步，
  预期会出现失败或退出码 `2`。
- 如果代码托管平台未被识别或没有可用 token，评论的
  markdown 会打印到任务日志中，而不是让执行失败。你的门禁
  仍然有效；你只是在日志里读结果。
- 该 action 运行在与托管平台无关的渲染器上：评论就是普通
  markdown，因此通过消费打印输出，同一个 `ci` 入口点也可以在 GitHub 之外使用。
- 配置发现、目标启动以及执行内部的就绪等待，都与本地执行
  相同；在你的 IDE 中能与 `run_tests` 配合的配置，
  在 CI 中无需改动即可工作。
