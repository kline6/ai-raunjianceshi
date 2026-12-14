"""针对零安装 Web 记录器代理和代理脚本的单元测试（M2 任务 4）。"""

from __future__ import annotations

import pytest
from divine_api.routers.generators import (
    get_recorder_agent_script,
)


@pytest.mark.asyncio
async def test_get_recorder_agent_script():
    """验证 get_recorder_agent_script 返回 javascript 媒体类型。"""
    response = await get_recorder_agent_script()
    assert response.media_type == "application/javascript"
    assert len(response.body) > 0
    assert b"Divine" in response.body or b"function" in response.body


@pytest.mark.asyncio
async def test_append_event_normalizes_naive_datetime():
    """验证 SQLite 中的 offset-naive expires_at 不会导致 TypeError。"""
    from datetime import datetime, timedelta
    from unittest.mock import AsyncMock, MagicMock

    from fastapi import Request, Response
    from divine_api.routers.generators import append_recorder_session_event
    from divine_shared.schemas.generator_input import RecorderEvent, RecorderEventKind

    naive_future = datetime.now() + timedelta(minutes=10)
    assert naive_future.tzinfo is None  # 确认朴素

    mock_row = MagicMock()
    mock_row.id = "rec_naive_123"
    mock_row.workspace_id = "ws_test"
    mock_row.status = "active"
    mock_row.expires_at = naive_future
    mock_row.captured_events_json = [{"kind": "navigate"}]

    mock_session = AsyncMock()

    class MockRepo:
        def __init__(self, s):
            pass

        async def get_by_id(self, sid, workspace_id=None):
            return mock_row

    class MockManager:
        def __init__(self, *args, **kwargs):
            pass

        async def append_event(self, sid, wid, payload):
            pass

    import divine_api.routers.generators as gen_mod

    orig_repo = gen_mod.RecorderSessionRepo
    orig_mgr = gen_mod.RecorderSessionManager
    orig_invoker = gen_mod._build_mcp_invoker
    gen_mod.RecorderSessionRepo = MockRepo
    gen_mod.RecorderSessionManager = MockManager
    gen_mod._build_mcp_invoker = MagicMock(return_value=MagicMock())

    try:
        mock_req = MagicMock(spec=Request)
        mock_req.headers = {"x-workspace-id": "ws_test"}
        mock_req.query_params = {}
        mock_resp = MagicMock(spec=Response)
        mock_resp.headers = {}

        event_payload = RecorderEvent(
            kind=RecorderEventKind.CLICK,
            timestamp=datetime.now(),
            selector="#btn-submit",
        )

        res = await append_recorder_session_event(
            session_id="rec_naive_123",
            payload=event_payload,
            request=mock_req,
            response=mock_resp,
            session=mock_session,
        )

        assert res["ok"] is True
        assert res["count"] == 1
        assert mock_resp.headers["Access-Control-Allow-Origin"] == "*"
    finally:
        gen_mod.RecorderSessionRepo = orig_repo
        gen_mod.RecorderSessionManager = orig_mgr
        gen_mod._build_mcp_invoker = orig_invoker


@pytest.mark.asyncio
async def test_options_recorder_session_sync():
    """验证同步记录器会话事件替换事件并返回更新后的计数。"""
    from unittest.mock import MagicMock

    from fastapi import Request
    from divine_api.routers.generators import options_recorder_session_sync

    mock_req = MagicMock(spec=Request)
    mock_req.headers = {"origin": "https://example.com"}

    resp = await options_recorder_session_sync(session_id="rec_test", request=mock_req)
    assert resp.status_code == 204
    assert resp.headers["Access-Control-Allow-Origin"] == "https://example.com"
    assert "PUT" in resp.headers["Access-Control-Allow-Methods"]


@pytest.mark.asyncio
async def test_sync_recorder_session_events_success():
    """验证 sync_recorder_session_events 会替换事件并返回更新后的计数."""
    from datetime import UTC, datetime, timedelta
    from unittest.mock import AsyncMock, MagicMock

    import divine_api.routers.generators as gen_mod
    from fastapi import Request, Response
    from divine_api.routers.generators import sync_recorder_session_events
    from divine_shared.schemas.generator_input import RecorderSyncRequest

    mock_session = AsyncMock()
    mock_row = MagicMock()
    mock_row.id = "rec_sync_123"
    mock_row.workspace_id = "ws_sync"
    mock_row.status = "active"
    mock_row.expires_at = datetime.now(tz=UTC) + timedelta(minutes=10)

    class MockRepo:
        def __init__(self, s):
            pass

        async def get_by_id(self, sid, workspace_id=None):
            return mock_row

    class MockManager:
        def __init__(self, *args, **kwargs):
            pass

        async def sync_events(self, sid, wid, events):
            pass

    orig_repo = gen_mod.RecorderSessionRepo
    orig_mgr = gen_mod.RecorderSessionManager
    orig_invoker = gen_mod._build_mcp_invoker
    gen_mod.RecorderSessionRepo = MockRepo
    gen_mod.RecorderSessionManager = MockManager
    gen_mod._build_mcp_invoker = MagicMock(return_value=MagicMock())

    try:
        mock_req = MagicMock(spec=Request)
        mock_req.headers = {"x-workspace-id": "ws_sync"}
        mock_req.query_params = {}
        mock_resp = MagicMock(spec=Response)
        mock_resp.headers = {}

        sync_payload = RecorderSyncRequest(
            events=[
                {"kind": "navigate", "url": "https://example.com/app"},
                {"kind": "click", "selector": "#btn-ok"},
            ]
        )

        res = await sync_recorder_session_events(
            session_id="rec_sync_123",
            payload=sync_payload,
            request=mock_req,
            response=mock_resp,
            session=mock_session,
        )

        assert res["ok"] is True
        assert res["count"] == 2
        assert mock_resp.headers["Access-Control-Allow-Origin"] == "*"
    finally:
        gen_mod.RecorderSessionRepo = orig_repo
        gen_mod.RecorderSessionManager = orig_mgr
        gen_mod._build_mcp_invoker = orig_invoker
