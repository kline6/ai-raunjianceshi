"""MCP 错误层级。

每个错误都带一个稳定的 ``code`` 字符串，于是 invoker / runner 能
不依赖 Python 类身份就区分 ``MCP_TOOL_TIMEOUT`` 与
``MCP_POOL_EXHAUSTED``（在这些错误跨队列传播时很有用）。

"""

from __future__ import annotations


class McpError(Exception):
    """MCP 层抛出的所有错误的基类。"""

    code: str = "MCP_GENERIC"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class McpProviderUnavailable(McpError):
    """服务商 id / name 未在请求的工作区注册。"""

    code = "MCP_PROVIDER_UNAVAILABLE"


class McpProviderUnhealthy(McpError):
    """服务商已注册，但当前被标记为 DOWN / 超过阈值的 DEGRADED。"""

    code = "MCP_PROVIDER_UNHEALTHY"


class McpToolTimeout(McpError):
    """工具调用超出 ``McpProviderConfig.call_timeout_seconds``。"""

    code = "MCP_TOOL_TIMEOUT"


class McpToolFailed(McpError):
    """工具返回 ``isError=true``，或在超时触发前抛出。"""

    code = "MCP_TOOL_FAILED"


class McpPoolExhausted(McpError):
    """连接池已达 ``max_sessions``，且队列等待超出 ``queue_timeout``。"""

    code = "MCP_POOL_EXHAUSTED"


class McpHandshakeFailed(McpError):
    """握手 / initialize() 失败，或在 ``spawn_timeout_seconds`` 处超时。"""

    code = "MCP_HANDSHAKE_FAILED"
