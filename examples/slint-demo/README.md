# slint-demo

用于演练内置 `slint-mcp` 服务商（M14 桌面测试）的确定性样例靶标。
它就是一个普通的 [Slint](https://slint.dev/) 界面 —— 不需要浏览器，也不需要
操作系统级的窗口自动化。

> **范围说明：** 这个示例放在这里仅用于 *演示/冒烟测试* 目的。
> 要真正自动化一个真实的 Slint 应用，你需要把 slint-mcp 执行器指向那个
> 应用自己的二进制，通过 `command_pin` 指定。本仓库里没有任何东西会读写
> `rdb` 仓库。

## 它如何对应到 slint-mcp 选择器

`slint-mcp` 通过 Slint 的**无障碍树**驱动应用（与屏幕阅读器使用的同一套
语义）。选择器优先级是：

1. `accessible-id`（最明确，类似一个 `data-testid`）
2. `accessible-label` + `accessible-role`

`ui/login-screen.slint` 里每个可交互元素都被标注：

| 控件     | `accessible-id`       | `accessible-role` | 用途                       |
|------------|-----------------------|-------------------|-------------------------------|
| LineEdit   | `input-email`         | text input        | 登录邮箱                   |
| LineEdit   | `input-password`      | text input        | 登录密码                |
| CheckBox   | `checkbox-remember`   | check box         | "记住我"                 |
| Button     | `btn-submit`          | button            | 提交 -> 状态 "submitted"  |
| Button     | `btn-reset`           | button            | 重置 -> 状态 "idle"        |
| Text       | `label-status`        | text              | 断言目标              |

## slint-mcp 步骤示例

下列步骤假定有一个执行器会启动 `UI/login-screen.slint`，并暴露一个
进程内渲染（无头软件渲染器）。

```yaml
- step: Fill the email field
  tool: slint.set_property
  params: { accessible_id: "input-email", value: "qa@example.com" }

- step: Type the password
  tool: slint.type_text
  params: { selector: '[id="input-password"]', text: "s3cret" }

- step: Toggle remember me
  tool: slint.click
  params: { selector: '[id="checkbox-remember"]' }

- step: Submit the form
  tool: slint.click
  params: { selector: '[id="btn-submit"]' }

- step: Assert the status text
  tool: slint.assert_text
  params: { selector: '[id="label-status"]', text: "submitted" }
```

当元素没有标注 `accessible-id` 时，选择器也可以用标签/角色对，例如
`{ label: "Submit", role: "button" }`。

## 运行它

`.slint` 文件是自包含的（只依赖 `std-widgets`），可用 Slint 的软件渲染器
无头渲染，因此在 CI 里不需要显示服务器也能跑。

slint-mcp 的完整协议契约、以及如何把执行器指向真实应用二进制，见
`docs/DESKTOP_TESTING.md`。
