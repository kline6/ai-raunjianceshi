"""ChatGPT 登录流程测试用例。

``start`` 和 ``poll`` 从不接触数据库，因此这些测试无需 Postgres 即可运行：会话是一个占位符，每次调用认证服务都会通过一个模拟传输。持久化（``finish``, ``ensure_fresh``）由 ``test_llm_config.py`` 中的 DB 后端测试集覆盖。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from divine_api.deps.scope import TenantContext
from divine_api.services import chatgpt_oauth_service as svc
from divine_shared.domain.enums import Role

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_CTX = TenantContext(workspace_id="ws_1", user_id="user_1", role=Role.OWNER)
_OTHER_CTX = TenantContext(workspace_id="ws_2", user_id="user_2", role=Role.OWNER)


@pytest.fixture(autouse=True)
def _clear_flows() -> Iterator[None]:
    """启动一个流，跳过当回调端口属于其他人的情况。

    端口不属于我们选择 —— OAuth 客户端白名单了 1455 端口 —— 所以在这个机器上运行的 Divine 或 Codex 登录会占用这些端口。跳过而不是报告一个与代码无关的失败。
    """
    _shutdown_all()
    yield
    _shutdown_all()


def _shutdown_all() -> None:
    for flow in list(svc._FLOWS.values()):
        flow.shutdown()
    svc._FLOWS.clear()


def _service(handler: Callable[[httpx.Request], httpx.Response]) -> svc.ChatGptOAuthService:
    # start/poll 从未触及会话，因此这里一个占位符就足够了。
    session = cast("AsyncSession", object())
    return svc.ChatGptOAuthService(session, _CTX, transport=httpx.MockTransport(handler))


def _device_started(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200, json={"device_auth_id": "dev1", "user_code": "ABCD-EFGH", "interval": "5"}
    )


async def _start(
    service: svc.ChatGptOAuthService, *, mode: svc.LoginMode, host: str
) -> dict[str, object]:
    """远程部署会获得设备流：一个 URL 加上一个短码。
    """
    try:
        return await service.start(mode=mode, request_host=host)
    except svc.ChatGptLoginError as exc:
        if exc.code == "CALLBACK_PORT_BUSY":
            pytest.skip(f"callback ports in use by another process: {exc.message}")
        raise


@pytest.mark.asyncio
async def test_device_start_returns_a_code_for_the_user_to_type() -> None:
    """浏览器重定向仅在点击者位于 API 的机器上时生效。"""
    service = _service(_device_started)

    started = await service.start(mode="device", request_host="divine.example.com")

    assert started["mode"] == "device"
    assert started["user_code"] == "ABCD-EFGH"
    assert started["verification_url"] == "https://auth.openai.com/codex/device"
    assert started["interval_s"] == 5
    assert isinstance(started["flow_id"], str)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("localhost", "browser"),
        ("127.0.0.1", "browser"),
        ("divine.example.com", "device"),
        ("192.168.1.20", "device"),
    ],
)
async def test_auto_picks_the_transport_the_host_can_actually_complete(
    host: str, expected: str
) -> None:
    """点击者必须在 API 的机器上，浏览器才会重定向。"""
    service = _service(_device_started)
    started = await _start(service, mode="auto", host=host)
    assert started["mode"] == expected


@pytest.mark.asyncio
async def test_browser_start_binds_the_allow_listed_port() -> None:
    """授权 URL 必须指向 OAuth 客户端接受的端口。"""
    service = _service(_device_started)

    started = await _start(service, mode="browser", host="localhost")

    authorize_url = started["authorize_url"]
    assert isinstance(authorize_url, str)
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A145" in authorize_url
    assert "code_challenge_method=S256" in authorize_url
    service.cancel(cast("str", started["flow_id"]))


@pytest.mark.asyncio
async def test_poll_reports_pending_until_the_user_approves() -> None:
    """设备端点返回 403 表示“尚未授权”，而不是失败。"""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        if path.endswith("/deviceauth/usercode"):
            return _device_started(request)
        if path.endswith("/deviceauth/token"):
            return httpx.Response(403)
        raise AssertionError(f"unexpected call to {path}")

    service = _service(handler)
    started = await service.start(mode="device", request_host="remote.example.com")

    status = await service.poll(cast("str", started["flow_id"]))

    assert status == {"status": "pending"}
    assert calls[-1].endswith("/deviceauth/token")


@pytest.mark.asyncio
async def test_poll_exchanges_the_code_once_approved() -> None:
    """授权会生成一个服务端生成的验证器，我们立即使用它。"""
    exchanged: dict[str, str] = {}
    id_token = _jwt_with_email("dev@example.com")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/deviceauth/usercode"):
            return _device_started(request)
        if path.endswith("/deviceauth/token"):
            return httpx.Response(
                200,
                json={
                    "authorization_code": "code1",
                    "code_verifier": "ver1",
                    "code_challenge": "chal1",
                },
            )
        if path == "/oauth/token":
            body = request.content.decode()
            exchanged["body"] = body
            return httpx.Response(
                200, json={"access_token": "at", "id_token": id_token, "refresh_token": "rt"}
            )
        raise AssertionError(f"unexpected call to {path}")

    service = _service(handler)
    started = await service.start(mode="device", request_host="remote.example.com")

    status = await service.poll(cast("str", started["flow_id"]))

    assert status == {"status": "ready", "account": "dev@example.com"}
    # 设备传输的代码是针对服务自身的回调发布的。
    assert "code_verifier=ver1" in exchanged["body"]
    assert "deviceauth%2Fcallback" in exchanged["body"]


@pytest.mark.asyncio
async def test_poll_is_idempotent_once_ready() -> None:
    """第二次查询不得重新花费一次性授权代码。"""
    token_calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/deviceauth/usercode"):
            return _device_started(request)
        if path.endswith("/deviceauth/token"):
            return httpx.Response(
                200,
                json={"authorization_code": "c", "code_verifier": "v", "code_challenge": "h"},
            )
        token_calls.append(1)
        return httpx.Response(200, json={"access_token": "at", "id_token": "it"})

    service = _service(handler)
    started = await service.start(mode="device", request_host="remote.example.com")
    flow_id = cast("str", started["flow_id"])

    assert (await service.poll(flow_id))["status"] == "ready"
    assert (await service.poll(flow_id))["status"] == "ready"
    assert len(token_calls) == 1


@pytest.mark.asyncio
async def test_poll_surfaces_a_hard_failure_with_its_code() -> None:
    """返回 500 会停止流程，而不是无限期地进行查询。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/deviceauth/usercode"):
            return _device_started(request)
        return httpx.Response(500)

    service = _service(handler)
    started = await service.start(mode="device", request_host="remote.example.com")

    status = await service.poll(cast("str", started["flow_id"]))

    assert status["status"] == "error"
    assert status["code"] == "DEVICE_POLL_FAILED"


@pytest.mark.asyncio
async def test_another_workspace_cannot_poll_someone_elses_flow() -> None:
    """流程 ID 是在工作区范围内定义的，而不仅仅是不可猜测的。"""
    service = _service(_device_started)
    started = await service.start(mode="device", request_host="remote.example.com")

    session = cast("AsyncSession", object())
    intruder = svc.ChatGptOAuthService(
        session, _OTHER_CTX, transport=httpx.MockTransport(_device_started)
    )
    with pytest.raises(svc.ChatGptLoginError) as exc:
        await intruder.poll(cast("str", started["flow_id"]))
    assert exc.value.code == "UNKNOWN_FLOW"


@pytest.mark.asyncio
async def test_an_expired_flow_is_forgotten() -> None:
    """设备代码在 15 分钟后失效；存储的流程不得超出它们的生命周期。"""
    service = _service(_device_started)
    started = await service.start(mode="device", request_host="remote.example.com")
    flow_id = cast("str", started["flow_id"])
    svc._FLOWS[flow_id].started_at = datetime.now(tz=UTC) - timedelta(minutes=16)

    with pytest.raises(svc.ChatGptLoginError) as exc:
        await service.poll(flow_id)
    assert exc.value.code == "UNKNOWN_FLOW"
    assert flow_id not in svc._FLOWS


# --- 浏览器回调监听器 --------------------------------------------------------
# # 在这个测试集中，我们定义了多个用例来验证登录功能。 # `login_test` 函数用于执行登录操作，并检查返回的状态码是否为200。 # `invalid_credentials` 测试用例用于验证无效的用户名和密码是否会导致401状态码。 # `successful_login` 测试用例用于验证有效的用户名和密码是否能成功登录并返回200状态码。 # `logout_test` 测试用例用于验证登出操作是否成功，返回的状态码应为204。 # `login_test` def test_login(): # Step 1: 发送登录请求 response = requests.post('http://example.com/api/login', data={'username': 'testuser', 'password': 'testpass'}) # Step 2: 检查响应状态码 assert response.status_code == 200 # `invalid_credentials` def test_invalid_credentials(): # Step 1: 发送登录请求，使用无效的凭据 response = requests.post('http://example.com/api/login', data={'username': 'invaliduser', 'password': 'invalidpass'}) # Step 2: 检查响应状态码 assert response.status_code == 401 # `successful_login` def test_successful_login(): # Step 1: 发送登录请求，使用有效的凭据 response = requests.post('http://example.com/api/login', data={'username': 'validuser', 'password': 'validpass'}) # Step 2: 检查响应状态码 assert response.status_code == 200 # `logout_test` def test_logout(): # Step 1: 登录 login_response = requests.post('http://example.com/api/login', data={'username': 'validuser', 'password': 'validpass'}) # Step 2: 检查登录是否成功 assert login_response.status_code == 200 # Step 3: 发送登出请求 logout_response = requests.post('http://example.com/api/logout') # Step 4: 检查登出是否成功 assert logout_response.status_code == 204
# 这些驱动了真实的套接字，因为它们覆盖的 bug 只存在于那里：浏览器对回调源的连接数多于重定向本身。
# 重新绑定是唯一重要的证明。


async def _request(port: int, target: str) -> bytes:
    """向回调监听器发送一个原始的 HTTP 请求行。"""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {target} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
    await writer.drain()
    body = await reader.read()
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    return body


async def _preconnect(port: int) -> None:
    """打开并关闭一个连接，不发送任何内容，就像浏览器所做的那样。"""
    _, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()


async def _browser_flow() -> tuple[svc.ChatGptOAuthService, str, str, int]:
    """启动浏览器模式流程；返回 (服务, 流程 ID, 状态, 端口)。"""
    service = _service(_device_started)
    started = await _start(service, mode="browser", host="localhost")
    flow_id = cast("str", started["flow_id"])
    url = urlparse(cast("str", started["authorize_url"]))
    query = parse_qs(url.query)
    state = query["state"][0]
    port = int(urlparse(query["redirect_uri"][0]).port or 0)
    return service, flow_id, state, port


@pytest.mark.asyncio
async def test_the_redirect_is_captured() -> None:
    """成功的路径：回调的代码就是交换将要花费的代码。"""
    service, flow_id, state, port = await _browser_flow()
    try:
        body = await _request(port, f"/auth/callback?code=abc&state={state}")
        assert b"200 OK" in body
        assert svc._FLOWS[flow_id].callback_code == "abc"
    finally:
        service.cancel(flow_id)


@pytest.mark.asyncio
async def test_a_browsers_extra_requests_do_not_undo_a_successful_sign_in() -> None:
    """预连接和 favicon 请求不得将捕获的代码转换为错误。

    这是一个回归问题：任何后续请求都会覆盖结果，因此
    登录在实际成功后几毫秒内失败。
    """
    service, flow_id, state, port = await _browser_flow()
    try:
        await _preconnect(port)
        await _request(port, f"/auth/callback?code=abc&state={state}")
        await _request(port, "/favicon.ico")
        await _preconnect(port)

        flow = svc._FLOWS[flow_id]
        assert flow.callback_code == "abc"
        assert flow.error is None
    finally:
        service.cancel(flow_id)


@pytest.mark.asyncio
async def test_a_repeated_redirect_does_not_replace_the_captured_code() -> None:
    """重新加载回调标签不得插入一个已花费的代码。"""
    service, flow_id, state, port = await _browser_flow()
    try:
        await _request(port, f"/auth/callback?code=first&state={state}")
        await _request(port, f"/auth/callback?code=second&state={state}")
        assert svc._FLOWS[flow_id].callback_code == "first"
    finally:
        service.cancel(flow_id)


@pytest.mark.asyncio
async def test_a_mismatched_state_is_refused_and_says_so() -> None:
    """我们没有启动的回调会使流程失败，并通知标签。"""
    service, flow_id, _state, port = await _browser_flow()
    try:
        body = await _request(port, "/auth/callback?code=abc&state=not-ours")
        assert b"400 Bad Request" in body
        assert b"Signed in" not in body
        flow = svc._FLOWS[flow_id]
        assert flow.callback_code is None
        assert "state mismatch" in (flow.error or "")
    finally:
        service.cancel(flow_id)


@pytest.mark.asyncio
async def test_a_denied_sign_in_reports_the_providers_reason() -> None:
    """`?error=access_denied` 是一个实际的结果，而不是一个无效的回调。"""
    service, flow_id, state, port = await _browser_flow()
    try:
        await _request(port, f"/auth/callback?error=access_denied&state={state}")
        assert svc._FLOWS[flow_id].error == "access_denied"
    finally:
        service.cancel(flow_id)


@pytest.mark.asyncio
async def test_the_callback_port_is_released_when_a_flow_ends() -> None:
    """失败的登录不得保持 1455 绑定——下一个登录需要绑定它。"""
    service, flow_id, _state, port = await _browser_flow()
    await _request(port, "/auth/callback?code=abc&state=wrong")

    status = await service.poll(flow_id)
    assert status["status"] == "error"

    # """使用 ChatGPT 流程状态测试登录。 ``start`` 和 ``poll`` 从未触及数据库，因此这些测试无需 Postgres 即可运行：会话是一个占位符，每次认证服务调用都通过一个模拟传输进行。持久化（``finish``, ``ensure_fresh``）由 ``test_llm_config.py`` 中的 DB 后端测试集覆盖。 """
    server = await asyncio.start_server(lambda r, w: None, host="127.0.0.1", port=port)
    server.close()
    service.cancel(flow_id)


@pytest.mark.asyncio
async def test_an_expired_browser_flow_releases_its_port() -> None:
    """TTL 清理曾用于丢弃流程但泄露了其后的套接字。"""
    service, flow_id, _state, port = await _browser_flow()
    svc._FLOWS[flow_id].started_at = datetime.now(tz=UTC) - timedelta(minutes=16)

    with pytest.raises(svc.ChatGptLoginError):
        await service.poll(flow_id)

    server = await asyncio.start_server(lambda r, w: None, host="127.0.0.1", port=port)
    server.close()


@pytest.mark.asyncio
async def test_finish_before_approval_is_rejected() -> None:
    """在用户实际登录之前，没有任何内容被持久化。"""
    service = _service(_device_started)
    started = await service.start(mode="device", request_host="remote.example.com")

    with pytest.raises(svc.ChatGptLoginError) as exc:
        await service.finish(
            cast("str", started["flow_id"]), credential_mode="api_key", model="gpt-4o"
        )
    assert exc.value.code == "NOT_APPROVED"


def _jwt_with_email(email: str) -> str:
    import base64
    import json

    def seg(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{seg(b'{}')}.{seg(json.dumps({'email': email}).encode())}.sig"
