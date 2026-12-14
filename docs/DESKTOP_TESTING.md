# 桌面测试（M14）—— 设计、slint-mcp 与 tauri-mcp 契约

> 交叉链接：[MCP_PLUGINS.md](./MCP_PLUGINS.md)、[ROADMAP.md](./ROADMAP.md)、
> [DATA_MODEL.md](./DATA_MODEL.md)、[DEPLOYMENT.md](./DEPLOYMENT.md)、
> [ARCHITECTURE.md](./ARCHITECTURE.md)、[BLACKBOX_UI_TESTING.md](./BLACKBOX_UI_TESTING.md)。
>
> 配套示例：[`examples/slint-demo/`](../examples/slint-demo/)。

本文档定义 **M14 桌面测试里程碑**（M14-1 .. M14-3）以及
**slint-mcp 线上契约**：任何外部执行器二进制都必须实现该契约，才能像 Playwright
操作浏览器 DOM 那样自动化一个 Slint 桌面应用。

---

## 1. 目标与非目标

**目标。** 让 Divine 的测试用例可以指向*桌面*应用（`target_kind =
FE_DESKTOP`），并用带类型的 MCP 工具驱动它 —— 点击、输入、读取状态、
断言文本/可见性/取值 —— 与浏览器步骤驱动 DOM 完全等价。

**非目标（本里程碑）。**
- 不做*任意*原生应用的 OS 级窗口自动化（由 M14-1 的
  computer-use 提供屏幕级兜底）。
- 不修改被测应用的源码。驱动器通过 Slint 的无障碍表面与应用通信；
  插桩钩子是可选的、需显式开启（见 [§4.2](#42-property-bridge-os-and-slint-only)）。
- 不把外部执行器二进制打包进 Divine 镜像。

---

## 2. 四种后端（M14-1 .. M14-3，外加 Tauri）

桌面自动化不是一个问题。Divine 在 `builtin_specs.py` 中随包提供**四份服务商配置**。
其中两个指向运行时通过 `command_pin` 解析的外部二进制（它们留在**镜像之外** —— 见
[DEPLOYMENT.md](./DEPLOYMENT.md)），且**不在本仓库中实现**；
`slint-mcp` 与 `tauri-mcp` 完全不需要二进制，以进程内方式随包提供。

| ID | M14 项 | 驱动 | 传输 | 最适用 |
|----|----------|--------|-----------|----------|
| `computer-use-mcp` | **M14-1** | 屏幕像素 + OS 输入 | stdio，`command_pin` | 任意遗留/原生应用；最后兜底 |
| `electron-mcp` | **M14-2** | Electron 内部的 Chrome DevTools Protocol（Playwright `_electron`） | stdio，`command_pin` | 带真实 DOM 的 Electron 应用 |
| `slint-mcp` | **M14-3** | Slint 自带的嵌入式 MCP 服务器 | **随包提供，进程内** | Slint 应用（Rust、跨平台、可选无头） |
| `tauri-mcp` | — | 应用内部提供的 W3C WebDriver（`tauri-plugin-wdio-webdriver`） | **随包提供，进程内** | Windows、Linux **与 macOS** 上的 Tauri 2 应用 |

> **本文档首次撰写之后，`slint-mcp` 的形态发生了变化。** 它当时被设计为一个
> 外部的 `slint-mcp` 二进制，而那个二进制从未被实现。Slint 1.17 让它变得
> 不必要：框架把 MCP 服务器*嵌进被测应用内部*，当应用带着 `SLINT_MCP_PORT`
> 运行、并以 `--features slint/mcp` 构建时，即可通过 HTTP 访问。因此该服务商
> 是一个**桥** —— `divine_mcp.bundled.slint` —— 它持有应用进程，并把下面的
> `slint.*` 契约映射到应用自带的工具上
> （`find_elements_by_id`、`click_element`、`set_element_value`、
> `dispatch_key_event`、`take_screenshot`、……）。契约的作用，就是在 Slint 重命名
> 其表面时让测试步骤保持稳定。
>
> `SLINT_EMIT_DEBUG_INFO=1` 是必需的：它决定元素 id 是否保留在编译后的 UI 中。
> `slint.screenshot` 返回一个 MCP image block，执行器据此存为 `SCREENSHOT` 产物。

### 2.1 路由与默认值

`routing.py` 把 `TargetKind.FE_DESKTOP` 映射到 `computer-use-mcp` 作为默认值。
需要结构信息的步骤则固定到更具体的服务商：

```python
DEFAULT_ROUTING = {
    ...
    TargetKind.FE_DESKTOP: ("computer-use-mcp", None),  # default = screen-level
}
```

- `computer-use-mcp` 是 FE_DESKTOP 的默认值（它对*任何*东西都有效）。
- 当可用的结构化驱动存在时，按步骤选择 `electron-mcp` / `slint-mcp` —— 相同的
  选择器语法，更好的保真度，更快，且支持无头模式。

### 2.2 驻留规则（command_pin）

`computer-use-mcp` 与 `electron-mcp` 不随镜像发布（`slint-mcp`
是随包提供的，不需要任何外部依赖 —— 见上文说明）。`command_pin` 把逻辑命令名
映射到由运维/CI 执行器提供的宿主机绝对路径二进制，因此：
- 镜像保持精简，执行器宿主机自行管理其二进制与版本；
- 不会有原生 GUI/Chrome/OS-API 依赖渗入 Divine 镜像；
- `examples/slint-demo` 与测试永远不会伸手进 `rdb` 仓库（该仓库
  只是*样例目标*，不被修改）。

---

### 2.3 tauri-mcp：一个标准协议，以及它为何重要

`tauri-mcp`（`divine_mcp.bundled.tauri`）与 `slint-mcp` 形态相同
—— 它持有应用进程，把稳定的 `tauri.*` 契约桥接到应用本来就支持的能力上 —— 但线上
协议不是定制的。它是 **W3C WebDriver**，由 `tauri-plugin-wdio-webdriver` 在应用内部提供。

两个后果：

* **macOS 可用。** 独立的 `tauri-driver` 二进制驱动平台的
  原生 WebDriver，且只支持 Windows 与 Linux。进程内服务器绕开了这一点，
  这也正是官方 `@wdio/tauri-service` 同样支持 macOS 的原因。没有付费组件，
  也不需要安装外部驱动。
* **没有任何应用专属逻辑。** 任何注册了该插件的 Tauri 2 应用都可被
  驱动，且应用自身代码永远不会知道自己正被测。

被测应用必须注册该插件后构建 —— 与 Slint 的交易相同。用 cargo feature 门禁它，
使发布构建不携带服务器：

```toml
[features]
wdio = ["dep:tauri-plugin-wdio-webdriver"]

[dependencies]
tauri-plugin-wdio-webdriver = { version = "1", optional = true }
```

```rust
let builder = tauri::Builder::default();
#[cfg(feature = "wdio")]
let builder = builder.plugin(tauri_plugin_wdio_webdriver::init());
```

`debug_assertions` 门禁是插件自身文档给出的替代方案，但它会在任何普通的
`tauri dev` 期间就打开端口；feature 不会。

**不要**把 `wdio-webdriver:default` 加入 `capabilities/*.json`。缺少该 feature 的
构建随后会因 `Permission ... not found` 失败，而且该集合无论如何都不会授予 IPC ——
插件是一个 HTTP 服务器，不是命令表面，没有列入清单它照样会起来。

工具：`tauri.launch`、`tauri.close`、`tauri.click`、`tauri.type_text`、
`tauri.get_text`、`tauri.assert_text`、`tauri.assert_visible`、`tauri.eval`、
`tauri.screenshot`、`tauri.start_video`、`tauri.stop_video`。选择器是 W3C
策略 —— 传入 `css` 或 `xpath`。

`tauri.screenshot` 返回一个 MCP image block，`tauri.stop_video` 返回一个 MP4
资源，执行器分别归档为 `SCREENSHOT` 与 `VIDEO` 产物。视频需要 PATH 中有 `ffmpeg`，
值得与 `DIVINE_EVIDENCE_RECORDING=1` 搭配：否则步骤完成得比采样器还快，
而一个通过用例的两帧录像什么也说明不了。

`tauri.eval` 是通往 Rust 的接缝：页面自带的
`window.__TAURI_INTERNALS__.invoke` 能触达真实命令，因此步骤可以断言
后端实际做了什么，而不只是 DOM 显示了什么。

`tauri.launch` 接受可选的 `command`；省略它即附着到已经在运行的应用 ——
这正是本地 `tauri dev` 会话想要的。

## 3. slint-mcp：选择器语法

`slint-mcp` 通过 Slint 的**无障碍树**驱动应用 —— 与屏幕阅读器使用的
语义相同 —— 因此不需要浏览器 DOM，（配合软件渲染器）也不需要显示服务器。

选择器是 JSON 对象。解析时的优先级：

1. `id` —— **Slint 元素 id**，写作 `Component::element-id`。应用以
   `SLINT_EMIT_DEBUG_INFO=1` 构建时编译器会保留它们，
   因此一个应用完全不需要无障碍标注就可被驱动。
2. `label` —— 无障碍标签，即用户读到的内容。它比看起来更需要：
   id 是*组件级*的，所以 `PrimaryButton::ta` 会匹配该组件在屏幕上的每个实例。
3. `index` —— 当两者都不唯一时的最后手段。

```jsonc
// by element id
{ "id": "ConnPicker::add-ta" }

// by what the user sees — the only way to tell two PrimaryButtons apart
{ "label": "New Query" }

// narrow an id down by label, or failing that by position
{ "id": "PrimaryButton::ta", "label": "Connect" }
{ "id": "CodeEditor::focus-scope", "index": 1 }
```

解析会**轮询**直到元素出现 —— `timeout_s`，默认 15s，`0` 表示立即失败。UI 是在
改变它的那次调用之后才稳定的（一次打开面板的点击会在面板渲染完成前返回），
所以只观察一次会让每个测试都变成竞态。畸形的选择器仍然立即失败：完全没有指定
元素是编写错误，不是时序问题。

`find_elements_by_id` 搜索的是*后代*，因此窗口自身的根 id 永远不会匹配；
请改用 `get_window_properties` 触达根节点。

### 3.1 在 `.slint` 源码中打标

示例界面通过 Slint 的无障碍属性为每个可交互元素打标
（由编译器渲染进无障碍树）：

```slint
Button {
    accessible-id: "btn-submit";
    accessible-label: "Submit";
    text: "Submit";
}
```

Divine 断言可识别的角色：`button`、`check box`、
`text input`、`text`、`heading`、`radio button`、`slider`、`combo box`、
`list`、`table`。未知角色降级为带 `id` 的通用节点。

---

## 4. slint-mcp 工具契约

执行器暴露一个标准 MCP 服务器（stdio 传输），由 `tools/list` 描述下列工具目录。
Divine 的 `invoker` 通过常规 `mcp` 客户端调用它们；每个工具返回结构化 JSON 结果，
并遵循 `divine_output` / `call_timeout` 语义。

### 4.1 生命周期

| 工具 | 参数 | 返回 / 效果 |
|------|--------|------------------|
| `slint.launch` | `path`（`.slint` 或应用二进制）、`args?`、`headless?`（默认 true） | 200 风格 `{ ok, pid, root }`；挂载 UI 树 |
| `slint.close` | — | 拆除该实例 |

### 4.2 属性桥（仅 OS + Slint）

| 工具 | 参数 | 返回 / 效果 |
|------|--------|------------------|
| `slint.get_property` | `selector`、`property?` | 解析到的元素的当前值（text / checked / value） |
| `slint.set_property` | `selector`、`value`、`property?` | 写入取值 |
| `slint.click` | `selector` | 在该元素上派发 `accessible-action-default()` |
| `slint.drag` | `selector`、`to_id`/`to_label` 或 `x`+`y`、`button?` | 在元素中心按下，插值移动到目标，释放 —— 区间选择、滑块、拖动排序 |
| `slint.accessibility_action` | `selector`、`action` | 调用无障碍动作（`Default_`、`Increment`、`Decrement`、……） |
| `slint.type_text` | `selector`、`text`、`clear?` | 设置文本输入内容（聚焦） |
| `slint.check` / `slint.uncheck` | `selector` | 切换复选框 |

> **属性桥只接触 OS+Slint 表面**：你显式暴露的 Slint 属性
> （例如 `out property <string> status-text`）加上 OS 级信号
> （焦点、几何）。它**不**读取任意应用状态，
> 从而让驱动器与应用内部解耦 —— 与编译后的
> `accessible-id` 同一套哲学。

### 4.3 断言

| 工具 | 参数 | 通过条件 |
|------|--------|----------------|
| `slint.assert_visible` | `selector`、`equals`（bool） | 元素存在（若给出，则还要求可见） |
| `slint.assert_text` | `selector`、`equals` | 解析到的文本等于字符串 |
| `slint.assert_checked` | `selector`、`equals`（bool） | 复选框状态等于 bool |
| `slint.assert_value` | `selector`、`equals` | 数值/标签取值等于 |

### 4.4 诊断

| 工具 | 参数 | 返回 |
|------|--------|---------|
| `slint.screenshot` | `selector?` | 窗口 / 元素的 base64 PNG |
| `slint.element_tree` | `max_elements?` | 窗口元素的扁平转储（ids、labels、handles），用于调试/单步 |
| `slint.start_video` / `slint.stop_video` | `interval_ms?` | 两次调用之间采样的帧，由 ffmpeg 编码为 MP4 并作为 VIDEO 产物附加 —— 执行记录展示交互过程，而不只是终态 |
| `slint.start_recording` / `slint.stop_recording` | — | 两次调用之间应用收到的事件，每个带 `Accepted` 或 `Ignored` —— 用以区分「步骤从未到达」与「应用忽略了它」 |

---

## 5. 执行模型

- 默认无头：Slint 的软件渲染器意味着 `slint.launch` 在
  无显示服务器的 CI 中也能工作；设置 `headless: false` 可在真实桌面上运行。
- 状态经由 Divine 现有的**步骤协议**往返：每个 `code`
  块声明 `tool` + `arguments` + 可选的 `assertions`（见
  `examples/slint-demo/` 中的 `suite.json`），因此桌面步骤是一等
  步骤，而不是另一套引擎。
- 确定性重放依赖 `accessible-id` 的稳定性：未打标的控件
  按 label+role 解析，而这只有在应用 UI 文案稳定时才稳定。

---

## 6. 测试策略（我们如何验证本里程碑）

1. **示例冒烟测试集** —— `examples/slint-demo/suite.json`（S1 空闲、S2
   提交、S3 重置），以 `FE_DESKTOP` 为目标、服务商为 `slint-mcp`。这是
   标准的重放产物，且可在 ZERO 层级运行。
2. **单元测试**（位于 `packages/mcp/tests`）—— 断言：
   - `routing.DEFAULT_ROUTING[TargetKind.FE_DESKTOP] == ("computer-use-mcp", None)`，
   - 三个桌面服务商都在 `BUILTIN_SPECS` 中注册，且带
     `kind == "desktop"`、`${provider}.launch` 工具，以及 `command_pin`
     驻留标记。
3. **契约一致性（可选框架）** —— 一个本地 `slint-mcp`
   实现（不在本仓库；`rdb` 仓库才是样例目标）必须
   满足 [§4](#4-slint-mcp-tool-contract) 中的 `tools/list` 目录，
   并能解析 `examples/slint-demo` 的选择器。

---

## 7. 范围外 / 后续

- **M14-2** Electron DOM 自动化细节（`electron-mcp` 配置中的 Playwright `_electron` 选型）。
- computer-use 之外的 OS 原生窗口查找/handle；面向非 Slint 应用的原生无障碍
  （macOS AX / Windows UIA）属于后续里程碑。
- 桌面的截图对比 / 视觉回归暂缓（见
  [ROADMAP.md](./ROADMAP.md) 待办清单）。
