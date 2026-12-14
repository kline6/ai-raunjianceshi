"""凭据门禁：缺少有效的 DIVINE_API_URL + DIVINE_API_KEY 组合时
MCP 服务器必须拒绝启动（密钥钉住目标工作区）。"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from types import TracebackType

import pytest
from divine_lifecycle import mcp_server


def test_serve_refuses_empty_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DIVINE_API_URL", raising=False)
    monkeypatch.delenv("DIVINE_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        mcp_server.serve(stdin=io.StringIO(""), stdout=io.StringIO())


def test_serve_refuses_blank_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIVINE_API_URL", "")
    monkeypatch.setenv("DIVINE_API_KEY", "")
    with pytest.raises(SystemExit):
        mcp_server.serve(stdin=io.StringIO(""), stdout=io.StringIO())


def test_serve_refuses_rejected_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIVINE_API_URL", "http://localhost:4000")
    monkeypatch.setenv("DIVINE_API_KEY", "sk_divine_bad")

    def reject(req: urllib.request.Request, timeout: float = 0) -> object:
        raise urllib.error.HTTPError(req.full_url, 401, "unauthorized", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", reject)
    with pytest.raises(SystemExit):
        mcp_server.serve(stdin=io.StringIO(""), stdout=io.StringIO())


def test_serve_refuses_unreachable_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIVINE_API_URL", "http://localhost:9")
    monkeypatch.setenv("DIVINE_API_KEY", "sk_divine_ok")

    def unreachable(req: urllib.request.Request, timeout: float = 0) -> object:
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", unreachable)
    with pytest.raises(SystemExit):
        mcp_server.serve(stdin=io.StringIO(""), stdout=io.StringIO())


class _OkResponse:
    def read(self) -> bytes:
        return b'{"workspaceId":"ws-1","llmStatus":"ready"}'

    def __enter__(self) -> _OkResponse:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> bool:
        return False


def test_serve_starts_with_valid_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DIVINE_API_URL", "http://localhost:4000/")
    monkeypatch.setenv("DIVINE_API_KEY", "sk_divine_ok")
    seen: list[str] = []

    def accept(req: urllib.request.Request, timeout: float = 0) -> _OkResponse:
        seen.append(req.full_url)
        assert req.get_header("Authorization") == "Bearer sk_divine_ok"
        return _OkResponse()

    monkeypatch.setattr(urllib.request, "urlopen", accept)
    out = io.StringIO()
    line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}) + "\n"
    mcp_server.serve(stdin=io.StringIO(line), stdout=out)
    assert seen == ["http://localhost:4000/api/v1/api-keys/whoami"]
    assert '"protocolVersion"' in out.getvalue()


def test_handle_answers_standard_probes() -> None:
    """Codex 与 GitHub Copilot CLI 在连接时会探测 ping/resources/prompts，
    并通过 ``ping`` 做健康检查。回应这些（而不是 -32601）才是让这些
    客户端不把服务器判为故障的原因 —— 这正是本测试守护的回归。"""
    cases = [
        ("ping", None),
        ("resources/list", "resources"),
        ("resources/templates/list", "resourceTemplates"),
        ("prompts/list", "prompts"),
    ]
    for method, empty_key in cases:
        resp = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": method})
        assert resp is not None
        assert "error" not in resp, f"{method} returned {resp.get('error')}"
        if empty_key is not None:
            assert resp["result"][empty_key] == []


def test_handle_unknown_method_still_errors() -> None:
    resp = mcp_server.handle({"jsonrpc": "2.0", "id": 9, "method": "does/not/exist"})
    assert resp is not None
    assert resp["error"]["code"] == -32601


def test_tool_schema_distinguishes_kwarg_and_config_tools() -> None:
    """校验非 kwarg 工具带必填 config_path，kwarg 工具带自定义 schema。"""
    resp = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert resp is not None
    tools = {t["name"]: t for t in resp["result"]["tools"]}  # type: ignore[index]

    # 非 kwarg 工具要求 config_path
    run_schema = tools["run_tests"]["inputSchema"]
    assert run_schema["required"] == ["config_path"]
    assert "config_path" in run_schema["properties"]

    analyze_schema = tools["analyze_project"]["inputSchema"]
    assert analyze_schema["required"] == ["config_path"]

    # kwarg 工具没有必填 config_path
    discover_schema = tools["blackbox_discover_app"]["inputSchema"]
    assert "url" in discover_schema["properties"]
    assert discover_schema["required"] == []

    # 专用 schema
    dataset_schema = tools["manage_test_case_dataset"]["inputSchema"]
    assert "schema" in dataset_schema["properties"]
    assert "old_column" in dataset_schema["properties"]
