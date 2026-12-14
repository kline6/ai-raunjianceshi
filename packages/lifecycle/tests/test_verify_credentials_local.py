"""MCP 启动需要有效的 Divine 凭据；不要求 LLM 就绪。"""

from __future__ import annotations

import os
from unittest import mock

from divine_lifecycle.mcp_server import verify_credentials


def test_credentials_are_required() -> None:
    with mock.patch.dict(os.environ, {}, clear=True):
        error = verify_credentials()
        assert error is not None
        assert "DIVINE_API_URL" in error


def test_valid_credentials_allow_mcp() -> None:
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = b'{"workspaceId":"ws-1"}'
    with (
        mock.patch.dict(
            os.environ,
            {"DIVINE_API_URL": "http://divine", "DIVINE_API_KEY": "sk_divine_test"},
            clear=True,
        ),
        mock.patch("urllib.request.urlopen", return_value=response),
    ):
        assert verify_credentials() is None
