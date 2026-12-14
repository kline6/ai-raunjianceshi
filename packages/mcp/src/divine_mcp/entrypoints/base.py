"""CustomMcpProviderBase ABC 与 CustomMcpSpec Pydantic 模型（M9-1）。

第三方包继承 :class:`CustomMcpProviderBase`，挂上
类级的 :class:`CustomMcpSpec`，并在
``divine.mcp_providers`` entry_points 组下注册该类，好让加载器发现它们。

``pyproject.toml`` 条目示例::

    [project.entry-points."divine.mcp_providers"]
    my-db-mcp = "my_package.mcp:MyDbMcpProvider"

随后该类由 :func:`divine_mcp.entrypoints.loader.discover_custom_mcp_providers`
发现，并由
:func:`divine_mcp.entrypoints.registry_hook.register_discovered_providers` 注入活注册表。

"""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel, Field


class CustomMcpSpec(BaseModel):
    """自定义 MCP 服务商的静态描述符。

    把它作为类级属性挂在每个
    :class:`CustomMcpProviderBase` 子类上。

    """

    name: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description="Unique provider name, e.g. 'my-db-mcp'.",
    )
    display_name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="")
    version: str = Field(
        ...,
        pattern=r"^\d+\.\d+\.\d+",
        description="Semver string, e.g. '1.0.0'.",
    )
    # "stdio" | "http" | "in_process"
    transport: str = Field(
        ...,
        description="Transport type: 'stdio', 'http', or 'in_process'.",
    )
    # stdio 传输：MCP 服务器进程的 argv。
    command: list[str] | None = None
    # http 传输：MCP 服务器的基础 URL。
    base_url: str | None = None
    author: str | None = None


class CustomMcpProviderBase(ABC):
    """抽象基类：自定义 MCP 服务商。

    子类必须：

    * 设置类级 :attr:`spec`，且其值为合法的 :class:`CustomMcpSpec`。
    * 实现 :meth:`invoke` 以分发工具调用。

    按契约，服务商是无状态的 —— invoker 可能从任意协程
    调用 :meth:`invoke`，实现不得在类级持有
    按调用可变的状态。

    """

    # 子类必须在类级覆盖它。
    spec: CustomMcpSpec

    @abstractmethod
    async def invoke(
        self,
        tool: str,
        args: dict[str, object],
    ) -> dict[str, object]:
        """在该自定义 MCP 服务商上调用一个具名工具。

        :param tool: 服务商通告的工具名。
        :param args: 原样转发的自由格式参数字典。
        :returns: 自由格式结果字典（content / metadata）。
        :raises McpToolFailed: 服务商在工具层报错时。
        :raises McpToolTimeout: 服务商耗时过长时。

        """
