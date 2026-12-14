"""执行器侧的单步执行器集合。

目前只暴露一个执行器 :func:`execute_step`：它把单个
:class:`divine_db.models.case.TestStep` 通过共享的
:class:`divine_mcp.invoker.McpInvoker` 分派给相应的 MCP 服务商。未来的执行器（M3
代理化翻译器、M4 自愈合重放）将作为本包下的同级模块。
"""
