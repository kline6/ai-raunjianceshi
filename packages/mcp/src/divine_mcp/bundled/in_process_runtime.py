"""进程内 MCP 服务器运行时（M1c Task 6 / Task 8 —— 内置服务商）。

内置服务商（api-http-mcp、postgres-mcp）在 Divine 进程内运行，
而不是起子进程：客户端与服务端共享一对内存 ``anyio`` 对象流。
本文件负责：

* :class:`BundledServer` :class:`~typing.Protocol` —— 每个内置
  服务商都实现的瘦形状，含 ``list_tools`` / ``call_tool``，
  于是这里的传输胶水无需导入具体服务器类
即可分发。
  * :data:`BUNDLED_BUILDERS` —— 以名字为键的注册表，把
  :attr:`McpProviderConfig.name` 映射到返回全新
  :class:`BundledServer` 的工厂。具体服务商在此自注册
  （``postgres-mcp`` 在 :mod:`divine_mcp.bundled.postgres`；api-http 落在
Task 6 / :mod:`divine_mcp.bundled.api_http`）。
  * :func:`in_process_client` —— :func:`divine_mcp.client._transport_context`
  为 :attr:`McpTransport.IN_PROCESS` 打开的异步上下文管理器。
  它构建具名服务器，把它接到由 :class:`mcp.server.Server` 垫片
  驱动的后台 ``mcp.Server.run`` 任务上，并向客户端一侧产出
``(read_stream, write_stream)``。

垫片路径让内置服务商实现与 ``mcp`` SDK 的
:class:`~mcp.server.Server` 装饰器体操解耦 —— 服务商只需
实现协议，由本模块把它适配成 :class:`~mcp.server.Server`。

"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any, Protocol

import anyio
from mcp.server import Server
from mcp.shared.memory import create_client_server_memory_streams
from mcp.types import (
    CallToolResult,
    EmbeddedResource,
    ImageContent,
    ListToolsResult,
    TextContent,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Sequence

    from mcp.server.context import ServerRequestContext
    from mcp.types import CallToolRequestParams, PaginatedRequestParams, Tool

    from divine_mcp.models import McpProviderConfig


class BundledServer(Protocol):
    """每个内置进程内服务器都实现的形状。

    每个方法返回*未包装*的领域载荷 —— 运行时把它们适配到
    :class:`mcp.server.Server` 的装饰器表面，于是服务商
    不必直接依赖 SDK。

    """

    async def list_tools(self) -> list[Tool]:
        """返回在 ``tools/list`` 上通告的工具目录。"""
        ...

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> Sequence[TextContent | ImageContent | EmbeddedResource]:
        """分发一次工具调用并返回 MCP 内容块。

        图片与内嵌资源块会原样传到
        ``CallToolResult``，服务商正是以此产出执行产物 ——
        截图作为 image，其他（录制、trace）作为
        resource blob。客户端在 ``divine_mcp.client`` 里
        解码两者。

        """
        ...

    async def aclose(self) -> None:
        """释放服务商自有的资源（连接池、socket……）。

        进程内会话拆除时调用。无事可释放的
        实现可以是空操作。

        """
        ...


_BUILDERS: dict[str, Callable[[McpProviderConfig], BundledServer]] = {}


#: 服务商名 -> 模块路径的映射，注册表未命中时惰性导入。
#: 让运行时能解析内置项，而不必强迫 bundled 子包的
#: ``__init__`` 提前导入每个服务商（那会把 ``psycopg``/``httpx``
#: 这类重依赖拖进导入图，即使根本用不到）。
_LAZY_MODULES: dict[str, str] = {
    "postgres-mcp": "divine_mcp.bundled.postgres",
    "api-http-mcp": "divine_mcp.bundled.api_http",
    # M2-10 新增的内置服务商。
    "graphql-mcp": "divine_mcp.bundled.graphql",
    "mysql-mcp": "divine_mcp.bundled.mysql",
    "mongo-mcp": "divine_mcp.bundled.mongo",
    "kubernetes-mcp": "divine_mcp.bundled.kubernetes",
    "grpc-mcp": "divine_mcp.bundled.grpc",
    # M14 桌面端。
    "slint-mcp": "divine_mcp.bundled.slint",
    "tauri-mcp": "divine_mcp.bundled.tauri",
}


def register_bundled_builder(
    name: str, builder: Callable[[McpProviderConfig], BundledServer]
) -> None:
    """把 ``builder`` 注册为内置服务商 ``name`` 的工厂。

    幂等重注册会覆盖前一条 —— 这让想在不动内置规格清单的
    前提下把真实内置服务商换成假实现的测试很方便。

    """
    _BUILDERS[name] = builder


def get_bundled_builder(name: str) -> Callable[[McpProviderConfig], BundledServer]:
    """按 ``name`` 查找先前注册的内置构建器。

    回退到从 :data:`_LAZY_MODULES` 导入匹配模块
    （这会触发其模块级的
    :func:`register_bundled_builder` 调用），于是调用方不必记得
    在打开会话前先导入内置服务商模块。

    Raises:
        KeyError: ``name`` 没有注册内置构建器，且未知任何惰性模块
            路径。

    """
    builder = _BUILDERS.get(name)
    if builder is not None:
        return builder
    module_path = _LAZY_MODULES.get(name)
    if module_path is None:
        raise KeyError(name)
    import importlib

    importlib.import_module(module_path)
    return _BUILDERS[name]


def _adapt_server(server: BundledServer, label: str) -> Server[object]:
    """把 :class:`BundledServer` 包进 :class:`mcp.server.Server`。

    SDK 通过构造函数的 ``on_*`` 可调用对象注册低层处理器，所以
    我们按会话把内置服务商的协程挂到一个新的 ``Server`` 实例上。

    """

    async def _list_tools(
        ctx: ServerRequestContext[object, Any], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        return ListToolsResult(tools=await server.list_tools())

    async def _call_tool(
        ctx: ServerRequestContext[object, Any], params: CallToolRequestParams
    ) -> CallToolResult:
        # v2 不再把抛出的异常自动包进
        # ``CallToolResult(is_error=True)``（它变成顶层 JSON-RPC
        # 错误）—— 我们自行恢复 v1 的行为，于是
        # ``BundledServer.call_tool`` 实现可以继续为工具执行失败
        # 抛 ``AssertionError``/``ValueError``，并由通用客户端
        # 呈现为 ``McpToolFailed``。
        try:
            content = await server.call_tool(params.name, params.arguments or {})
        except Exception as exc:
            return CallToolResult(content=[TextContent(type="text", text=str(exc))], is_error=True)
        return CallToolResult(content=list(content), is_error=False)

    app: Server[object] = Server(label, on_list_tools=_list_tools, on_call_tool=_call_tool)
    return app


@contextlib.asynccontextmanager
async def in_process_client(
    provider: McpProviderConfig,
) -> AsyncIterator[tuple[Any, Any]]:
    """产出连接到内置服务器的客户端侧 ``(read, write)`` 流。

    经 :func:`get_bundled_builder`、以 :attr:`McpProviderConfig.name`
    为键解析内置构建器。用 :func:`mcp.shared.memory.create_client_server_memory_streams`
    的一对内存流把 :class:`mcp.server.Server` 放到后台 ``anyio``
    任务上。退出时取消服务器任务并 await
    :meth:`BundledServer.aclose`。

    """
    try:
        builder = get_bundled_builder(provider.name)
    except KeyError as exc:
        raise NotImplementedError(
            f"in-process transport for {provider.name!r} not implemented yet"
        ) from exc

    bundled = builder(provider)
    app = _adapt_server(bundled, provider.name)

    async with create_client_server_memory_streams() as (client_streams, server_streams):
        server_read, server_write = server_streams
        async with anyio.create_task_group() as tg:

            async def _run_server() -> None:
                # ``raise_exceptions=True`` 让断言 / 编程错误
                # 在测试中立刻可见，而不是被吞成 ``isError=true`` 内容；
                # 无论哪种情况，客户端层都会把它们呈现为
                # :class:`McpToolFailed`。
                await app.run(
                    server_read,
                    server_write,
                    app.create_initialization_options(),
                    raise_exceptions=False,
                )

            tg.start_soon(_run_server)
            try:
                yield client_streams
            finally:
                tg.cancel_scope.cancel()
                with contextlib.suppress(Exception):
                    await bundled.aclose()
