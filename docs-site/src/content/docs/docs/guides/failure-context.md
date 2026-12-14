---
title: 失败上下文信息包
description: get_failure_context 返回什么、它的 8 KB 字节预算如何工作，以及智能体如何利用这个信息包修复出错的代码。
---

当一次执行失败时，智能体需要足够的上下文来修复应用代码：
是哪个步骤失败了、错误是什么、页面实际长什么样，以及
应用记录了哪些日志。它不需要 40 MB 的 trace，也不需要一段它无法
观看的录像。`get_failure_context` 恰好返回这片中间地带：为每个失败用例
提供一份结构化的 markdown 信息包，按字节预算裁剪以适配智能体上下文窗口。

## 何时调用它

只要某次执行报告了失败的测试，且你（或你的智能体）打算修复代码，
就调用 `get_failure_context`。工具描述里逐字写了这一点，
因此 MCP 智能体在 `run_tests` 变红之后会自行使用它。它永不
重跑任何东西：它读取上一次本地执行留下的、已存储的 `reports/summary.json`。

- 没有任何历史执行：返回一个错误信封，提示你先运行生命周期。
- 有历史执行但没有失败：返回成功信封，`failure_context` 为空，
  `failed_cases: 0`。
- 有历史执行且有失败：返回信息包。

## 它返回什么

标准的工具信封，信息包放在 `data` 中：

```json
{
  "success": true,
  "summary": "2 failing case(s); context ready for repair",
  "data": {
    "failure_context": "## Test: user_can_submit_checkout ...",
    "failed_cases": 2
  },
  "artifacts": [],
  "errors": []
}
```

`failure_context` 是一份 markdown 文档。每个失败用例占一节，
以 `---` 分隔。

## 每个用例小节包含什么

| 区块 | 内容 | 过滤规则 |
|-------|---------|--------|
| 标题 | 用例标题、失败步骤序号（占总步数）、可选分类标签如 `[STALE]` 或 `[FLAKE]` | 第一个 FAILED 或 ERROR 步骤 |
| **步骤** | 失败步骤的描述 | |
| **错误** | 最内层的错误信息（调用栈中最后一行非空内容） | 上限 500 个字符 |
| **失败时的 DOM** | 裁剪到失败选择器周边行的 HTML 片段，两侧各加 2 行上下文 | 按行设上限，避免压缩成一行的巨型内容淹没匹配项 |
| **控制台** | 浏览器控制台输出 | 只有错误与警告，取最后 20 行 |
| **网络** | 请求日志 | 只有非 2xx/3xx 响应，取最后 10 条，每条含最多 400 个字符的响应体 |
| **产物证据** | 指向截图和视频文件的链接 | `file://` URI；缺失的文件会被跳过，永不致命 |

DOM 片段是选择器感知的：失败的选择器会被拆成词元
（`#submit-btn` 拆成 `submit`、`btn`），只有包含这些词元的行
以及邻近上下文会被保留。正因如此，智能体才能看到"按钮
还在，只是 id 变了"，而不必读整个页面。

## 字节预算

信息包默认硬性上限为 8192 字节。上限作用于
编码后的字节，因此多字节内容无法偷偷让输出超预算。

- 预算在失败用例之间平均分配，每个用例有 1024 字节的
  下限。
- 在一个用例内部，DOM 片段最多占用该用例预算的三分之一。

因此失败越多，每节越短，但每个失败用例
始终都会被呈现。

## 输出示例

单个失败用例的信息包大致如下：

````markdown
## Test: user_can_submit_checkout (FAIL at step 3/6)

**Step 3/6**: Click the checkout submit button

**Error**: TimeoutError: locator("#submit-btn") not found after 15000ms

**DOM at failure** (excerpt):
```html
…
<form class="checkout-form">
  <button id="checkout-submit" class="btn-primary">Place order</button>
</form>
…
```

**Console** (error/warning only):
[error] Uncaught TypeError: Cannot read properties of null (reading 'submit')

**Network** (failures only):
POST http://localhost:3000/api/checkout -> 500 {"error":"cart is empty"}

**Evidence**: [screenshot](file:///.../TC003.png) · [video](file:///.../TC003.webm)
````

读到这段内容的智能体一次就能看到完整故事：测试在找
`#submit-btn`，而 DOM 显示按钮现在渲染为 `#checkout-submit`，控制台
显示了一个空引用，API 返回了 500。这就足够判断
修复该落在应用代码、页面标记还是测试里。

## 数据从哪里来

- **事实来源**：配置输出目录下的 `reports/summary.json`，
  由上一次执行写入。只包含 FAILED 和 ERROR 的用例。
- **产物证据链接**：执行产生的截图与视频文件名，解析为
  绝对的 `file://` URI。文件缺失时只会丢掉该链接而不会报错；
  部分信息包好过没有信息包。
- **DOM、控制台、网络**：每个测试可选的 `<TC>.context.json` 旁路文件，
  在启用产物证据记录时由前端记录器写入。没有该旁路文件时
  这些区块就干脆不出现，信息包仍然带着
  步骤、错误和产物证据链接。

执行最初如何捕获截图、录像和步骤结果，参见[产物证据](/docs/concepts/evidence/)。

## 智能体如何使用它

来自[智能体工作流](/docs/guides/agent-workflow/)的闭环：

```text
run_tests            -> success=false, 2 failed
get_failure_context  -> bundle above
edit the app code    -> restore the stable id, fix the null access
run_tests            -> success=true
```

由于信息包是 JSON 信封中的普通 markdown，智能体不需要
解析截图，也不需要翻看录像。它读取摘录、把失败的
选择器映射到实际的 DOM，然后改代码。产物证据链接始终
可供人工可视化验证修复结果。

:::note
同一个渲染器也支撑 CI 的 PR 评论，只是预算更小：每个失败用例 1500
字节。评论展示简短摘录；完整的 8 KB
信息包始终可以通过 `get_failure_context` 获取。参见
[使用 GitHub Action 做 CI](/docs/guides/ci-github-action/)。
:::

## 值得了解的边界情况

- **分类标签**：当执行数据对失败做了分类（例如某个用例的目标
  在其下方发生变化，标为 STALE）时，该标签会被
  追加到用例标题后，这样智能体就能在动手改代码之前先降低不稳定或过时
  用例的优先级。
- **没有选择器，就没有词元**：如果失败的选择器无法产出可用的词元，
  DOM 区块会回退为文档开头直到预算上限的内容。
- **后端执行**：信息包对任何 mode 都有效；DOM、控制台和网络
  区块只在存在旁路文件时出现，而那是前端记录器的
  功能。
