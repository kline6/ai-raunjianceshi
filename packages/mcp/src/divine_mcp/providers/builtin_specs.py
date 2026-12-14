"""内置 MCP 服务商规格（默认对每个工作区注册）。

这三个服务商随 runner / API 镜像分发，并在注册表加载时向
每个工作区通告。用户注册的自定义服务商
（``mcp_providers`` 中的行）按 ``name`` 覆盖它们。

路由默认值（``is_default_for_target``）驱动
:func:`divine_mcp.routing.resolve_provider` —— 它们可按工作区经
``workspace_capabilities.features_json.routing_overrides`` 覆盖。

"""

from __future__ import annotations

from divine_mcp.bundled.playwright import DECLARED_TOOLS
from divine_mcp.models import McpProviderConfig, McpTransport

BUILTIN_SPECS: list[McpProviderConfig] = [
    McpProviderConfig(
        id="builtin:api-http-mcp",
        workspace_id="_builtin_",
        name="api-http-mcp",
        kind="http",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://api-http",
        config_json={
            "tools": [
                "http.request",
                "http.assert_status",
                "http.assert_json_path",
                "http.assert_header",
                "http.assert_pdf_text",
            ]
        },
        is_default_for_target={"BE_REST": True},
        max_sessions=8,
    ),
    McpProviderConfig(
        id="builtin:playwright-mcp",
        workspace_id="_builtin_",
        name="playwright-mcp",
        kind="browser",
        transport=McpTransport.STDIO,
        endpoint="npx -y @playwright/mcp@latest --browser chromium --isolated --headless",
        command=[
            "npx",
            "-y",
            "@playwright/mcp@latest",
            "--browser",
            "chromium",
            "--isolated",
            "--headless",
        ],
        config_json={
            "version_pin": "@playwright/mcp@latest",
            "tools": [t.name for t in DECLARED_TOOLS],
        },
        is_default_for_target={"FE_WEB": True},
        max_sessions=2,
        # 浏览器自动化需要宽松超时：首次启动可能由 `npx` 拉取
        # 该包并下载 / 启动浏览器，而真实页面加载与交互
        # 常常超出 30s 默认值。预算不足在冷启动执行时会表现为
        # ``MCP_TOOL_TIMEOUT: browser_navigate ... 30.0s``。
        spawn_timeout_seconds=120.0,
        call_timeout_seconds=90.0,
    ),
    McpProviderConfig(
        id="builtin:postgres-mcp",
        workspace_id="_builtin_",
        name="postgres-mcp",
        kind="db",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://postgres",
        config_json={
            "tools": [
                "db.query",
                "db.exec",
                "db.insert",
                "db.delete",
                "db.assert_row_exists",
                "db.assert_row_count",
            ]
        },
        is_default_for_target={"DATA": True},
        max_sessions=4,
    ),
    # M2-10 —— 新增的内置服务商。全部在进程内；其后端驱动
    # 在调用时惰性导入，于是列出工具 / 加载注册表
    # 从不把重依赖拖进导入图。
    McpProviderConfig(
        id="builtin:graphql-mcp",
        workspace_id="_builtin_",
        name="graphql-mcp",
        kind="api",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://graphql",
        config_json={"tools": ["graphql.query", "graphql.mutate", "graphql.assert_data"]},
        is_default_for_target={"BE_GRAPHQL": True},
        max_sessions=8,
    ),
    McpProviderConfig(
        id="builtin:mysql-mcp",
        workspace_id="_builtin_",
        name="mysql-mcp",
        kind="db",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://mysql",
        config_json={
            "tools": ["db.query", "db.exec", "db.assert_row_count"],
        },
        max_sessions=4,
    ),
    McpProviderConfig(
        id="builtin:mongo-mcp",
        workspace_id="_builtin_",
        name="mongo-mcp",
        kind="db",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://mongo",
        config_json={
            "tools": ["mongo.find", "mongo.insert_one", "mongo.delete", "mongo.assert_count"],
        },
        max_sessions=4,
    ),
    McpProviderConfig(
        id="builtin:kubernetes-mcp",
        workspace_id="_builtin_",
        name="kubernetes-mcp",
        kind="infra",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://kubernetes",
        config_json={"tools": ["k8s.get", "k8s.list", "k8s.assert_condition"]},
        is_default_for_target={"INFRA": True},
        max_sessions=2,
    ),
    McpProviderConfig(
        id="builtin:grpc-mcp",
        workspace_id="_builtin_",
        name="grpc-mcp",
        kind="api",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://grpc",
        config_json={"tools": ["grpc.call", "grpc.assert_response"]},
        is_default_for_target={"BE_GRPC": True},
        max_sessions=4,
    ),
    # M14 —— 桌面端（FE_DESKTOP）。``computer-use-mcp`` 与 ``electron-mcp`` 是
    # 外部 stdio 二进制，runner 镜像**不**分发它们：各自
    # 通过注册 / ``command_pin`` 解析真实路径（例如
    # ``command_pin = /opt/divine/computer-use-mcp``）。下面的 ``command`` 只
    # 是可发现性提示（一个安装后必须存在于 PATH 的二进制）。
    # ``slint-mcp`` 完全不需要这些 —— 见其下方说明。
    #
    # ``computer-use-mcp`` 是通用兜底：OS 级截图 + 点击
    # 控制，所以它路由为 FE_DESKTOP 默认。``slint-mcp`` 与
    # ``electron-mcp`` 通过各自的可访问树 / DOM 接缝驱动应用，
    # 按步骤显式钉定（或经工作区路由覆盖）—— 远比屏幕控制
    # 确定，所以应用是 Slint 或 Electron 时优先用它。
    # 见 docs/DESKTOP_TESTING.md。
    McpProviderConfig(
        id="builtin:computer-use-mcp",
        workspace_id="_builtin_",
        name="computer-use-mcp",
        kind="desktop",
        transport=McpTransport.STDIO,
        command=["computer-use-mcp"],
        config_json={
            "tools": [
                "desktop.screenshot",
                "desktop.click",
                "desktop.type_text",
                "desktop.scroll",
                "desktop.move",
                "desktop.assert_visible",
            ]
        },
        is_default_for_target={"FE_DESKTOP": True},
        max_sessions=2,
        # 首次连接时 OS 控制可能较慢（截屏服务启动）。
        spawn_timeout_seconds=60.0,
        call_timeout_seconds=45.0,
    ),
    McpProviderConfig(
        id="builtin:electron-mcp",
        workspace_id="_builtin_",
        name="electron-mcp",
        kind="desktop",
        transport=McpTransport.STDIO,
        command=["electron-mcp"],
        config_json={
            "tools": [
                "electron.launch",
                "electron.click",
                "electron.type_text",
                "electron.get_property",
                "electron.assert_text",
                "electron.assert_visible",
                "electron.screenshot",
                "electron.close",
            ]
        },
        max_sessions=2,
        spawn_timeout_seconds=120.0,
        call_timeout_seconds=60.0,
    ),
    # 与两位邻居不同，它是内置进程内的：Slint 1.17 把 MCP
    # 服务器放在被测应用*内部*，因此没有独立二进制
    # 需要安装或钉定。该服务商是桥，它接管应用进程并把
    # 这些工具映射到应用自己的工具上 —— 见 divine_mcp.bundled.slint。
    McpProviderConfig(
        id="builtin:slint-mcp",
        workspace_id="_builtin_",
        name="slint-mcp",
        kind="desktop",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://slint",
        config_json={
            "tools": [
                "slint.launch",
                "slint.click",
                "slint.drag",
                "slint.set_property",
                "slint.get_property",
                "slint.press_key",
                "slint.assert_visible",
                "slint.assert_text",
                "slint.assert_checked",
                "slint.assert_property",
                "slint.assert_value",
                "slint.screenshot",
                "slint.element_tree",
                "slint.start_video",
                "slint.stop_video",
                "slint.start_recording",
                "slint.stop_recording",
                "slint.accessibility_action",
                "slint.close",
            ]
        },
        max_sessions=2,
        # Rust 的 Slint 测试载体在启动时要做编译 / 链接检查，冷启动
        # 执行时文件加载可能很慢；给它和 playwright 一样的余量。
        spawn_timeout_seconds=120.0,
        call_timeout_seconds=60.0,
    ),
    # 与 slint-mcp 同理，内置进程内：WebDriver 服务器
    # 就在被测应用内部（tauri-plugin-wdio-webdriver），
    # 因此没有二进制需要安装或钉定。与 slint 不同，线路协议是
    # 标准 —— W3C WebDriver —— 这也正是它在 macOS 上可用的原因：
    # 那里并没有独立的 tauri-driver。
    McpProviderConfig(
        id="builtin:tauri-mcp",
        workspace_id="_builtin_",
        name="tauri-mcp",
        kind="desktop",
        transport=McpTransport.IN_PROCESS,
        endpoint="in-process://tauri",
        config_json={
            "tools": [
                "tauri.launch",
                "tauri.close",
                "tauri.click",
                "tauri.type_text",
                "tauri.get_text",
                "tauri.assert_text",
                "tauri.assert_visible",
                "tauri.eval",
                "tauri.screenshot",
                "tauri.start_video",
                "tauri.stop_video",
            ]
        },
        max_sessions=2,
        # 冷启动一个内置桌面应用再加上它的 webview 慢到
        # 值得给 playwright 量级的预算。
        spawn_timeout_seconds=120.0,
        call_timeout_seconds=60.0,
    ),
]


def build_playwright_provider(
    workspace_id: str,
    *,
    headless: bool = True,
    video: str = "off",
    viewport_size: str | None = None,
) -> McpProviderConfig:
    """构建工作区作用域的 playwright-mcp 服务商配置。

    headless 为 False（有头模式）时省略 --headless，并给服务商 ID
    加上 :headed 后缀，于是 McpPool 把有头浏览器会话与
    无头会话隔离，二者永不碰撞，也不跨执行泄漏。

    """
    command = [
        "npx",
        "-y",
        "@playwright/mcp@latest",
        "--browser",
        "chromium",
        "--isolated",
        "--caps=devtools",
    ]
    if headless:
        command.append("--headless")
    if viewport_size:
        command.extend(["--viewport-size", viewport_size])

    provider_id = (
        f"builtin:playwright-mcp:{workspace_id}"
        if headless
        else f"builtin:playwright-mcp:{workspace_id}:headed"
    )
    return McpProviderConfig(
        id=provider_id,
        workspace_id=workspace_id,
        name="playwright-mcp",
        kind="browser",
        transport=McpTransport.STDIO,
        command=command,
        config_json={
            "version_pin": "@playwright/mcp@latest",
            "headless": headless,
            "video": video,
            **({"viewport_size": viewport_size} if viewport_size else {}),
        },
        is_default_for_target={"FE_WEB": True},
        max_sessions=2,
        spawn_timeout_seconds=120.0,
        call_timeout_seconds=90.0,
    )
