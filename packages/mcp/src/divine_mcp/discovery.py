"""连接到一个 MCP 服务商，握手，并列出其工具（M2-7）。

自定义 MCP 注册流程（docs/MCP_PLUGINS.md 第 5.3 节）
在持久化前校验服务商：对提供的传输打开会话，
执行 MCP ``initialize`` 握手，调用 ``tools/list``，
并捕获通告的工具目录 + 服务器版本。任何一环失败都以
:class:`McpDiscoveryError` 呈现，于是 API 层能用结构化错误
拒绝这次注册，而不是写下一行死记录。

本模块有意与传输无关 —— 它依赖
:func:`divine_mcp.client.open_session`，所以同一条代码路径可校验 stdio、
SSE 与 WebSocket 服务商。

"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import structlog

from divine_mcp.client import open_session
from divine_mcp.errors import McpError

if TYPE_CHECKING:
    from divine_mcp.models import McpProviderConfig, McpToolResult

log = structlog.get_logger(__name__)


class McpDiscoveryError(McpError):
    """服务商无法连接或未通告任何工具时抛出。"""


@dataclass
class DiscoveredTool:
    """``tools/list`` 通告的单个工具。"""

    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)


@dataclass
class DiscoveryResult:
    """一次成功发现探测的结果。"""

    tools: list[DiscoveredTool]
    server_version: str | None = None


async def discover_provider(
    provider: McpProviderConfig,
    *,
    timeout_seconds: float = 30.0,
) -> DiscoveryResult:
    """针对 ``provider`` 打开会话，执行 ``tools/list``，返回目录。

    Raises:
        McpDiscoveryError: 握手失败、探测超时，或服务器通告了零个工具
            （空目录被视为服务商配置错误 —— 健康的 MCP 服务器
            至少暴露一个工具）。

    """
    try:
        session = await asyncio.wait_for(open_session(provider), timeout=timeout_seconds)
    except TimeoutError as exc:
        raise McpDiscoveryError(
            f"connection to {provider.name!r} timed out after {timeout_seconds}s"
        ) from exc
    except Exception as exc:
        raise McpDiscoveryError(f"could not connect to {provider.name!r}: {exc}") from exc

    try:
        raw = await asyncio.wait_for(session.list_tools(), timeout=timeout_seconds)
    except Exception as exc:
        raise McpDiscoveryError(f"tools/list failed for {provider.name!r}: {exc}") from exc
    finally:
        await session.cleanup()

    if not raw:
        raise McpDiscoveryError(f"{provider.name!r} advertised no tools")

    tools = [
        DiscoveredTool(
            name=str(t["name"]),
            description=str(t.get("description", "")),
            input_schema=dict(t.get("input_schema", {})),
        )
        for t in raw
    ]
    log.info("mcp.discovery.ok", provider=provider.name, tool_count=len(tools))
    return DiscoveryResult(tools=tools, server_version=session.server_version)


async def invoke_tool(
    provider: McpProviderConfig,
    tool: str,
    arguments: dict[str, Any],
    *,
    timeout_seconds: float = 30.0,
) -> McpToolResult:
    """打开一次性会话并调用 ``tool``（M2-8 的工具浏览器路径）。

    与 :class:`divine_mcp.invoker.McpInvoker`（带连接池、带审计的 runner
    路径）不同，这里起一个全新会话、调用一个工具、再拆掉它 ——
    适合开发者的「试一下」表单。审计与角色门禁在
    API 层。

    Raises:
        McpDiscoveryError: 会话无法打开。
        McpToolTimeout / McpToolFailed: 从工具调用原样传出。

    """
    try:
        session = await asyncio.wait_for(open_session(provider), timeout=timeout_seconds)
    except TimeoutError as exc:
        raise McpDiscoveryError(
            f"connection to {provider.name!r} timed out after {timeout_seconds}s"
        ) from exc
    except Exception as exc:
        raise McpDiscoveryError(f"could not connect to {provider.name!r}: {exc}") from exc

    try:
        return await session.call_tool(tool, arguments, timeout_seconds=timeout_seconds)
    finally:
        await session.cleanup()
