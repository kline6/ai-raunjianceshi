"""自定义 MCP 服务商入口层（M9-1）。

第三方包通过 ``divine.mcp_providers`` entry_points 组暴露
自定义 MCP 服务商。加载器在进程启动时发现它们；
注册表钩子把它们注入活的
:class:`~divine_mcp.registry.McpRegistry`。

"""
