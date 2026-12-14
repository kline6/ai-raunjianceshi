"""Divine API 的官方 Python SDK（M4-5）。

在 Divine REST API 之上的一层轻量、带类型的 ``httpx`` 客户端。接口面跟随
``/openapi.json`` 提供的 OpenAPI schema；可以据此生成完整的 codegen 客户端，
但这个手写客户端让常见流程
（列出用例、触发 + 轮询执行、列出 MCP 服务商）保持顺手且依赖极轻。

示例::

    from divine_sdk import DivineClient

    client = DivineClient("https://divine.example", token="...", workspace_id="ws_1")
    cases = client.list_cases()
    run = client.create_run(case_id=cases[0]["id"])
"""

from divine_sdk.client import DivineAPIError, DivineClient

__all__ = ["DivineAPIError", "DivineClient"]
__version__ = "0.16.0"  # x-release-please-version
