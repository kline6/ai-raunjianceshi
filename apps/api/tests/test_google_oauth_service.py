"""使用 Google 登录的流程状态测试。

``start``、``poll`` 和 ``submit_callback_url`` 从不接触数据库，因此这些测试无需 Postgres：会话是一个占位符，每个令牌端点调用都通过模拟传输进行。持久化（``finish``）由数据库支持的测试集覆盖。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from divine_api.deps.scope import TenantContext
from divine_api.services import google_oauth_service as svc
from divine_api.services import oauth_flows
from divine_shared.domain.enums import Role

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_CTX = TenantContext(workspace_id="ws_1", user_id="user_1", role=Role.OWNER)
_OTHER_CTX = TenantContext(workspace_id="ws_2", user_id="user_2", role=Role.OWNER)


@pytest.fixture(autouse=True)
def _clear_flows() -> Iterator[None]:
    """隔离共享的流程存储并释放其背后的套接字。"""
    _shutdown_all()
    yield
    _shutdown_all()


def _shutdown_all() -> None:
    for flow in list(oauth_flows.FLOWS.values()):
        flow.shutdown()
    oauth_flows.FLOWS.clear()


def _tokens(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={"access_token": "ya29.live", "refresh_token": "1//r", "expires_in": 3599},
    )


def _unused(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"no HTTP call expected, got {request.url}")


def _service(
    handler: Callable[[httpx.Request], httpx.Response] = _unused,
    *,
    ctx: TenantContext = _CTX,
) -> svc.GoogleOAuthService:
    session = cast("AsyncSession", object())
    return svc.GoogleOAuthService(session, ctx, transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_a_localhost_request_gets_a_loopback_listener() -> None:
    """浏览器模式绑定一个临时端口并将重定向指向它。"""
    started = await _service().start(mode="auto", request_host="localhost:4000")

    assert started["mode"] == "browser"
    flow = oauth_flows.FLOWS[cast("str", started["flow_id"])]
    port = int(urlparse(cast("str", flow.redirect_uri)).port or 0)
    assert port > 0
    # 端口真的被绑定：在流程存活期间，其他任何内容都不能占用它。
    with pytest.raises(OSError):
        server = await asyncio.start_server(lambda r, w: None, host="127.0.0.1", port=port)
        server.close()


@pytest.mark.asyncio
async def test_a_remote_request_falls_back_to_paste_and_opens_no_socket() -> None:
    """对于云平台，Google 没有设备流，因此粘贴是唯一的备用方案。"""
    started = await _service().start(mode="auto", request_host="divine.example.com")

    assert started["mode"] == "paste"
    flow = oauth_flows.FLOWS[cast("str", started["flow_id"])]
    assert flow.closers == []


@pytest.mark.asyncio
async def test_the_authorize_url_carries_pkce_and_forces_offline_consent() -> None:
    """没有这些 Google 问题，返回用户将没有刷新令牌。"""
    started = await _service().start(mode="paste", request_host="divine.example.com")
    query = parse_qs(urlparse(cast("str", started["authorize_url"])).query)

    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    assert query["code_challenge_method"] == ["S256"]
    flow = oauth_flows.FLOWS[cast("str", started["flow_id"])]
    assert query["state"] == [flow.state]
    assert flow.code_verifier is not None


@pytest.mark.asyncio
async def test_a_pasted_url_is_exchanged_for_tokens() -> None:
    """粘贴模式的全部意义：没有监听器，但登录仍然有效。"""
    service = _service(_tokens)
    started = await service.start(mode="paste", request_host="divine.example.com")
    flow_id = cast("str", started["flow_id"])
    state = oauth_flows.FLOWS[flow_id].state

    ready = await service.submit_callback_url(
        flow_id, url=f"http://127.0.0.1:8765/?state={state}&code=4/abc"
    )

    assert ready["status"] == "ready"
    assert ready["has_refresh_token"] is True


@pytest.mark.asyncio
async def test_a_pasted_url_from_another_sign_in_is_refused() -> None:
    """状态是 CSRF 保护，而粘贴模式是错误 URL 最容易出错的地方。"""
    service = _service()
    started = await service.start(mode="paste", request_host="divine.example.com")

    with pytest.raises(svc.GoogleLoginError) as err:
        await service.submit_callback_url(
            cast("str", started["flow_id"]),
            url="http://127.0.0.1:8765/?state=someone-else&code=4/abc",
        )
    assert err.value.code == "STATE_MISMATCH"


@pytest.mark.asyncio
async def test_polling_a_browser_flow_reports_pending_until_the_redirect_lands() -> None:
    """尚未交换的内容必须看起来不像是失败。"""
    service = _service(_tokens)
    started = await service.start(mode="browser", request_host="localhost:4000")
    flow_id = cast("str", started["flow_id"])

    assert (await service.poll(flow_id))["status"] == "pending"

    # 模拟浏览器重定向落地到监听器。
    oauth_flows.FLOWS[flow_id].callback_code = "4/abc"
    ready = await service.poll(flow_id)

    assert ready["status"] == "ready"
    # 监听器在没有任何内容可捕获时立即释放。
    assert oauth_flows.FLOWS[flow_id].closers == []


@pytest.mark.asyncio
async def test_another_workspaces_flow_id_does_not_resolve() -> None:
    """流程存储是进程级的；工作区检查决定了它的范围。"""
    started = await _service().start(mode="paste", request_host="divine.example.com")

    with pytest.raises(svc.GoogleLoginError) as err:
        await _service(ctx=_OTHER_CTX).poll(cast("str", started["flow_id"]))
    assert err.value.code == "UNKNOWN_FLOW"


@pytest.mark.asyncio
async def test_a_chatgpt_flow_id_does_not_resolve_here() -> None:
    """一个存储，两个提供者 —— 流程只能由其自身的服务驱动。"""
    from divine_api.services import chatgpt_oauth_service as chatgpt_svc

    oauth_flows.FLOWS["borrowed"] = chatgpt_svc._PendingFlow(
        workspace_id="ws_1", started_at=datetime.now(tz=UTC)
    )

    with pytest.raises(svc.GoogleLoginError) as err:
        await _service().poll("borrowed")
    assert err.value.code == "UNKNOWN_FLOW"


@pytest.mark.asyncio
async def test_a_cancelled_flow_releases_its_port() -> None:
    """监听器超出其流程的生存期会导致每个被放弃的登录占用一个套接字。"""
    service = _service()
    started = await service.start(mode="browser", request_host="localhost:4000")
    flow_id = cast("str", started["flow_id"])
    port = int(urlparse(cast("str", oauth_flows.FLOWS[flow_id].redirect_uri)).port or 0)

    service.cancel(flow_id)

    assert flow_id not in oauth_flows.FLOWS
    server = await asyncio.start_server(lambda r, w: None, host="127.0.0.1", port=port)
    server.close()
    with contextlib.suppress(Exception):
        await server.wait_closed()


@pytest.mark.asyncio
async def test_projects_reads_the_flow_token_before_anything_is_persisted() -> None:
    """项目是 ``finish`` 所需的一项内容，因此在流程中中途被选中。"""
    seen_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "cloudresourcemanager" in str(request.url):
            seen_auth.append(request.headers.get("authorization"))
            return httpx.Response(200, json={"projects": [{"projectId": "p-1", "name": "First"}]})
        return _tokens(request)

    service = _service(handler)
    started = await service.start(mode="paste", request_host="divine.example.com")
    flow_id = cast("str", started["flow_id"])
    state = oauth_flows.FLOWS[flow_id].state
    await service.submit_callback_url(
        flow_id, url=f"http://127.0.0.1:8765/?state={state}&code=4/abc"
    )

    found = await service.projects(flow_id)

    assert [p.project_id for p in found] == ["p-1"]
    assert seen_auth == ["Bearer ya29.live"]


@pytest.mark.asyncio
async def test_projects_before_approval_is_refused() -> None:
    """尚未读取任何令牌，因此说这一点比空列表更好。"""
    service = _service()
    started = await service.start(mode="paste", request_host="divine.example.com")

    with pytest.raises(svc.GoogleLoginError) as err:
        await service.projects(cast("str", started["flow_id"]))
    assert err.value.code == "NOT_APPROVED"


@pytest.mark.asyncio
async def test_antigravity_signs_in_with_the_bundled_client() -> None:
    """提供者开箱即用且无需配置。"""
    from divine_core.code_assist import ANTIGRAVITY_CLIENT_ID, ANTIGRAVITY_PROVIDER

    session = cast("AsyncSession", object())
    service = svc.GoogleOAuthService(
        session, _CTX, transport=httpx.MockTransport(_unused), variant_key=ANTIGRAVITY_PROVIDER
    )

    started = await service.start(mode="paste", request_host="divine.example.com")
    assert ANTIGRAVITY_CLIENT_ID in cast("str", started["authorize_url"])


@pytest.mark.asyncio
async def test_a_configured_antigravity_sign_in_asks_for_its_own_scopes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无法基于 Google 登录：两个未请求的范围。"""
    from urllib.parse import parse_qs

    from divine_core.code_assist import ANTIGRAVITY_PROVIDER

    monkeypatch.setenv("DIVINE_LLM_ANTIGRAVITY_OAUTH_CLIENT_ID", "operator-client-id")
    monkeypatch.setenv("DIVINE_LLM_ANTIGRAVITY_OAUTH_CLIENT_SECRET", "operator-secret")

    session = cast("AsyncSession", object())
    service = svc.GoogleOAuthService(
        session, _CTX, transport=httpx.MockTransport(_unused), variant_key=ANTIGRAVITY_PROVIDER
    )
    started = await service.start(mode="paste", request_host="divine.example.com")
    query = parse_qs(urlparse(cast("str", started["authorize_url"])).query)

    assert query["client_id"] == ["operator-client-id"]
    scope = query["scope"][0]
    assert "cclog" in scope
    assert "experimentsandconfigs" in scope
