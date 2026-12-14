"""内置 playwright-mcp 服务商元数据（M1c Task 7）。

把上游 ``@playwright/mcp`` Node 包包装成 stdio 子进程。真正的
子进程 + stdio 管道由 :func:`divine_mcp.client.open_session`
在 ``McpProviderConfig.transport == McpTransport.STDIO`` 时处理 ——
本模块是纯元数据层，它：

* 暴露 :data:`PLAYWRIGHT_SPEC`，即用于描述内置服务商的模板
  ``McpProviderConfig``（kind/transport/command/env），以及
* 暴露 :data:`DECLARED_TOOLS`，即上游 MCP 服务器通告的工具的
  *信息性*目录。权威清单仍来自运行时的 ``McpSession.list_tools()`` ——
  :data:`DECLARED_TOOLS` 仅用于文档、
  UI 提示与 ZERO 层级能力列举。

启动契约
--------
该服务商经 ``npx -y @playwright/mcp@latest`` 启动。``-y`` 标志是
有意的：它告诉 ``npx`` 在首次调用安装该包时假定「是」，从而让
握手保持非交互（否则 :func:`divine_mcp.client._drive_session` 里的
stdio 传输会卡在 ``Are you ok to proceed? (y)`` 提示上）。浏览器
自动探测由 Playwright 自己处理；我们有意传空的 ``env``，使子进程继承
父级 ``PATH`` / ``HOME`` 而不泄漏 Divine 的密钥。

Docker 自动安装（推迟到 M1c Task 10 —— runner 脚手架 —— 或 M2 打磨）
-----------------------------------------------------------------------------
对气隙 / 冷启动部署，runner 镜像**应当**在构建时预装
该 Node 包与 Chromium 浏览器，好让首次执行
不必付出 ``npx`` 安装代价::

# Dockerfile.runner / Dockerfile.api
    RUN npm install -g @playwright/mcp@latest \
    && npx -y playwright install --with-deps chromium

这个改动不属于本任务 —— Task 7 只增加元数据
层。Dockerfile 的更新单独跟踪。

工具目录
--------
:data:`DECLARED_TOOLS` 镜像上游 ``@playwright/mcp`` 通告的
表面。该包从点号名（``browser.navigate``）迁移到
下划线名（``browser_navigate``），所以本目录跟踪当前
运行时契约，而 runner 为历史存储的步骤
保留一小段兼容垫片。


"""

from __future__ import annotations

from divine_mcp.models import McpProviderConfig, McpToolSchema, McpTransport

#: 启动内置服务商所用的 ``npx`` argv。必须带 ``-y``，
#: 以保持安装握手非交互（见模块 docstring）。
#: ``--browser chromium`` 钉住 Playwright 托管的 chromium 构建：
#: linux/arm64 runner 镜像上并没有默认的 Chrome channel 二进制，
#: ``--isolated`` 让浏览器 profile 每会话留在内存里，于是并发
#: 或连续测试执行绝不会在磁盘锁文件（~/Library/Caches/...）上碰撞。
PLAYWRIGHT_COMMAND: list[str] = [
    "npx",
    "-y",
    "@playwright/mcp@latest",
    "--browser",
    "chromium",
    "--isolated",
    "--headless",
]


#: 信息性工具目录。权威清单来自运行时的
#: ``McpSession.list_tools()``；这里仅用于文档 / UI 提示。
DECLARED_TOOLS: list[McpToolSchema] = [
    McpToolSchema(name="browser_navigate", description="Navigate to a URL"),
    McpToolSchema(name="browser_click", description="Click on a DOM element"),
    McpToolSchema(name="browser_type", description="Type into a focused field"),
    McpToolSchema(name="browser_take_screenshot", description="Capture a screenshot artifact"),
    McpToolSchema(name="browser_evaluate", description="Evaluate JS in the page context"),
    McpToolSchema(name="browser_wait_for", description="Wait for a selector / state"),
    McpToolSchema(name="browser_snapshot", description="Return an accessibility snapshot"),
    McpToolSchema(name="browser_hover", description="Hover a DOM element"),
    McpToolSchema(name="browser_press_key", description="Press a keyboard key"),
    McpToolSchema(name="browser_select_option", description="Select an option in a form control"),
]


#: 内置 playwright-mcp 服务商的模板 :class:`McpProviderConfig`。
#:
#: ``id`` 与 ``workspace_id`` 承载注册表使用的 ``builtin:`` / ``_builtin_``
#: 哨值；调用 :func:`bootstrap_playwright_provider` 可在注册表加载时
#: 为特定工作区重新绑定 ``workspace_id``。
PLAYWRIGHT_SPEC: McpProviderConfig = McpProviderConfig(
    id="builtin:playwright-mcp",
    workspace_id="_builtin_",
    name="playwright-mcp",
    kind="playwright-mcp",
    transport=McpTransport.STDIO,
    command=PLAYWRIGHT_COMMAND,
    env={},
    config_json={
        "version_pin": "@playwright/mcp@latest",
        "tools": [t.name for t in DECLARED_TOOLS],
        "declared_tools": [t.name for t in DECLARED_TOOLS],
    },
    is_default_for_target={"FE_WEB": True},
    max_sessions=2,
    spawn_timeout_seconds=30.0,
)


def bootstrap_playwright_provider(workspace_id: str) -> McpProviderConfig:
    """由 :data:`PLAYWRIGHT_SPEC` 构建工作区绑定的 :class:`McpProviderConfig`。

    注册表加载器在启动时为每个工作区调用它，于是内置服务商
    以正确的 ``workspace_id`` 出现在该工作区的服务商列表里 ——
    底层规格模板保持不变。

    Args:
        workspace_id: 目标工作区的 ID。不可为空；
            :class:`McpProviderConfig` 校验器强制 ``min_length=1``。

    Returns:
        由 :data:`PLAYWRIGHT_SPEC` 克隆而来、``workspace_id`` 已重绑的
        全新 :class:`McpProviderConfig`。``id`` 会加上工作区命名空间，
        于是两个工作区在注册表索引里永不冲突。

    Raises:
        pydantic.ValidationError: ``workspace_id`` 为空 / 只有空白。

    """
    # ``model_copy(update=...)`` 有意跳过校验，所以把重绑后的配置
    # 过一遍 ``model_validate``，为传入用户输入的调用方强制
    # ``workspace_id`` / ``id`` 上的 ``min_length=1`` 不变量。
    return McpProviderConfig.model_validate(
        PLAYWRIGHT_SPEC.model_copy(
            update={
                "id": f"builtin:playwright-mcp:{workspace_id}",
                "workspace_id": workspace_id,
            }
        ).model_dump()
    )
