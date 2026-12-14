"""MCP 层的 Pydantic v2 模型（docs/MCP_PLUGINS.md）。

这些类型是 runner / agent 与 MCP 客户端层之间的线上形状。
``McpProviderConfig`` 是打开会话所依据的内存表示；``McpToolResult``
是一次工具调用归一化后的返回值；``McpHealthStatus`` 是
后台健康监视器持久化的快照。

``McpTransport`` 在落盘传输枚举（``stdio``/``sse``/``ws``，
位于 :mod:`divine_shared.domain.enums`，并以 ``mcp_transport`` Postgres ENUM
持久化到 Postgres）之外增加了一个进程内变体。``IN_PROCESS``
只存在于内存：它从不经过数据库往返 —— 内置服务商
（api-http-mcp、postgres-mcp）经一对内存流启动，不起子进程。
因此我们让线上侧枚举（数据库列）不含这个仅用于内置的值，
而在这里定义一个更丰富的客户端枚举。

"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class McpTransport(StrEnum):
    """通用客户端理解的传输模式。

    镜像 :class:`divine_shared.domain.enums.McpTransport`，外加一个仅
    供内置内存服务商使用的 ``IN_PROCESS`` 值。

    """

    STDIO = "stdio"
    SSE = "sse"
    WS = "ws"
    IN_PROCESS = "in_process"


class McpHealthState(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"
    UNKNOWN = "unknown"


class McpToolSchema(BaseModel):
    """``tools/list`` 通告的单个工具条目。"""

    model_config = ConfigDict(str_strip_whitespace=True)
    name: Annotated[str, Field(min_length=1)]
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)


class McpProviderConfig(BaseModel):
    """通用客户端消费的服务商连接规格。

    既承载持久化列（``id``、``workspace_id``、``name`` 等），
    也承载连接池调优旋钮（``max_sessions``、``idle_ttl_seconds`` 等）。内置
    服务商使用合成的 ``builtin:*`` id 与哨兵工作区
    ``_builtin_`` —— 它们不存于 Postgres。

    """

    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)
    id: Annotated[str, Field(min_length=1)]
    workspace_id: Annotated[str, Field(min_length=1)]
    name: Annotated[str, Field(min_length=1)]
    kind: Annotated[str, Field(min_length=1)]
    transport: McpTransport
    endpoint: str = ""
    command: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    config_json: dict[str, Any] = Field(default_factory=dict)
    secrets_ref: str | None = None
    is_default_for_target: dict[str, bool] = Field(default_factory=dict)
    max_sessions: int = 4
    idle_ttl_seconds: int = 60
    spawn_timeout_seconds: float = 10.0
    call_timeout_seconds: float = 30.0


class McpArtifact(BaseModel):
    """工具调用产出的一个产物（截图、HAR、DOM 转储等）。"""

    kind: Literal[
        "SCREENSHOT",
        "HAR",
        "DOM_SNAPSHOT",
        "CONSOLE_LOG",
        "VIDEO",
        "TRACE",
        "CUSTOM",
    ]
    filename: str
    content_type: str
    bytes_: bytes | None = Field(default=None, alias="bytes", repr=False)
    text: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class McpToolCall(BaseModel):
    """调用方对一次工具调用的描述。"""

    provider: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    run_id: str | None = None
    step_id: str | None = None
    workspace_id: str | None = None


class McpToolResult(BaseModel):
    """工具调用归一化后的结果。

    ``ok=False`` 表示工具返回 ``isError=true``，或在超时触发前抛出；
    硬超时下客户端抛 :class:`McpToolTimeout`，而不是返回
    ``McpToolResult``。

    """

    ok: bool
    output: dict[str, Any] = Field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    artifacts: list[McpArtifact] = Field(default_factory=list)
    duration_ms: int = 0
    error_code: str | None = None
    error_message: str | None = None


class McpHealthStatus(BaseModel):
    """一次探测快照 —— 健康监视器每 tick 对每个服务商产出。"""

    provider_id: str
    name: str
    state: McpHealthState
    latency_ms: int | None = None
    error: str | None = None
    checked_at: datetime
