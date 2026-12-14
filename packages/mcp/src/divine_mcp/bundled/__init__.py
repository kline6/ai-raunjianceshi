"""内置服务商（api-http、postgres 等）的进程内服务器构建器。

导入本包会把每个内置服务商的构建器注册进进程内运行时
注册表，于是 :func:`divine_mcp.client.open_session` 能按名字
解析它们（``api-http-mcp``、``postgres-mcp`` 等）。

"""

from __future__ import annotations

from divine_mcp.bundled.api_http import ApiHttpServer, build_api_http_server
from divine_mcp.bundled.in_process_runtime import register_bundled_builder

# 注册是模块级的，所以在导入时恰好发生一次。通用客户端惰性
# 导入 ``in_process_runtime``，后者间接导入本包，从而注册内置
# 构建器。自定义服务商可以自己调用 :func:`register_bundled_builder`
# 来扩充注册表。
register_bundled_builder("api-http-mcp", build_api_http_server)

__all__ = ["ApiHttpServer", "build_api_http_server"]
