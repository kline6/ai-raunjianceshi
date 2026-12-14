"""``packages/mcp/tests`` 的共享 fixture。

``--import-mode=importlib`` 不会把 tests 目录放进 ``sys.path``，因此
同级的辅助模块（如 ``mcp_server_mock``）默认无法从测试文件里
导入。我们在这里把 tests 目录加进 ``sys.path``，于是测试可以
``from mcp_server_mock import MockMcpServer``，而无需 tests/__init__.py。

"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from mcp_server_mock import MockMcpServer  # noqa: E402


@pytest.fixture
def mock_mcp_server(tmp_path: Path) -> Iterator[MockMcpServer]:
    """为单个测试落地一份 stdio 模拟 MCP 服务脚本。

    函数级作用域，因为 :func:`tmp_path` 是函数级作用域。写脚本
    不到 1 KB，开销可以忽略。

    """
    yield MockMcpServer(tmp_path)
