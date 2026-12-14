"""使用 ChatGPT 登录——工作区 LLM 配置的登录编排。

驱动协议所需的三步 UI 舞：``start`` 交给浏览器要打开的东西，
``poll`` 等待用户批准，``finish`` 把已批准的会话变成
已存储的 :class:`LLMConfig`。

两种传输方式，由 ``mode`` 选择：

* ``device``——用户打开页面并输入短码。无监听、无
  重定向 URI，因此无论 Divine 跑在笔记本上还是藏在域名后面都可用。
* ``browser``——经典重定向，需要在 1455 端口占一个 socket，
  因为 OAuth 客户端白名单里没有别的重定向 URI。仅当
  点击的人与 API 进程在同一台机器上时可用。

``auto`` 对 localhost 请求选 ``browser``，否则选 ``device``。

两种花掉已批准会话的方式，在 ``finish`` 时选择：

* ``api_key``——用 id token 换一个真实 OpenAI API 密钥，并像
  任何粘贴的密钥那样存储。按 API 费率计费，且对服务商层
  毫无要求。
* ``subscription``——保留令牌并调用 ChatGPT 后端，从
  用户的 ChatGPT 套餐里扣费。

协议本身位于 :mod:`divine_core.chatgpt_oauth`；本模块只
承载状态机、持久化与审计轨迹。
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

import httpx
import structlog
from divine_core.chatgpt_oauth import (
    CALLBACK_PORTS,
    ChatGptOAuthError,
    DeviceCode,
    build_authorize_url,
    callback_redirect_uri,
    device_poll_once,
    device_redirect_uri,
    device_start,
    exchange_code,
    exchange_for_api_key,
)
from divine_core.llm_credentials import CHATGPT_PROVIDER, refresh_stored
from divine_core.oauth import OAuthTokens, StoredOAuthTokens, generate_pkce, needs_refresh
from divine_db.models.llm_config import AUTH_METHOD_API_KEY, AUTH_METHOD_OAUTH
from divine_db.repositories.llm_configs import LLMConfigRepo, LLMConfigUpdate

from divine_api.services.llm_config_service import LLMConfigService
from divine_api.services.oauth_flows import (
    FLOWS as _FLOWS,
)
from divine_api.services.oauth_flows import (
    OAuthLoginError,
    PendingFlow,
    bind_loopback_listener,
    read_callback,
)
from divine_api.services.oauth_flows import (
    drop as _drop,
)
from divine_api.services.oauth_flows import (
    prune as _prune,
)
from divine_api.settings import get_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_db.models.llm_config import LLMConfig

    from divine_api.deps.scope import TenantContext

log = structlog.get_logger(__name__)

LoginMode = Literal["auto", "device", "browser"]
CredentialMode = Literal["api_key", "subscription"]
FlowStatus = Literal["pending", "ready", "error"]

_HTTP_TIMEOUT = 30.0
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", ""})
#: 回调端口上唯一一条决定流程结局的路径。
_CALLBACK_PATH = "/auth/callback"


class ChatGptLoginError(OAuthLoginError):
    """登录步骤失败。``code`` 是面向 API 的错误码。"""


@dataclass
class _PendingFlow(PendingFlow):
    """一次 ChatGPT 登录——设备传输携带一个浏览器传输没有的 code。"""

    mode: Literal["device", "browser"] = "browser"
    device: DeviceCode | None = None


class ChatGptOAuthService:
    """按工作区作用域的「使用 ChatGPT 登录」流程。"""

    def __init__(
        self,
        session: AsyncSession,
        ctx: TenantContext,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._session = session
        self._ctx = ctx
        self._llm = LLMConfigRepo(session)
        self._client_id = get_settings().chatgpt_oauth_client_id
        # 只有测试会传传输实现；生产与真实签发方对话。
        self._transport = transport

    # --- 启动 ---------------------------------------------------------------

    async def start(self, *, mode: LoginMode, request_host: str) -> dict[str, object]:
        """开始一次登录并返回 UI 需要展示给用户的内容。"""
        _prune()
        resolved = self._resolve_mode(mode, request_host)
        flow_id = secrets.token_urlsafe(16)
        flow = _PendingFlow(
            workspace_id=self._ctx.workspace_id,
            mode=resolved,
            started_at=datetime.now(tz=UTC),
        )

        if resolved == "device":
            async with self._http() as client:
                flow.device = await device_start(client, client_id=self._client_id)
        else:
            await self._start_browser(flow, flow_id)

        _FLOWS[flow_id] = flow
        return self._describe(flow_id, flow)

    def _resolve_mode(self, mode: LoginMode, request_host: str) -> Literal["device", "browser"]:
        """``auto`` 需要重定向落在调用方自己的机器上。"""
        if mode != "auto":
            return mode
        host = request_host.split(":", 1)[0].strip().lower()
        return "browser" if host in _LOCAL_HOSTS else "device"

    async def _start_browser(self, flow: _PendingFlow, flow_id: str) -> None:
        """打开回调监听器并构建授权 URL。"""
        verifier, challenge = generate_pkce()
        state = secrets.token_urlsafe(16)
        port = await self._listen_for_callback(flow, flow_id)
        flow.state = state
        flow.code_verifier = verifier
        flow.redirect_uri = callback_redirect_uri(port)
        flow.authorize_url = build_authorize_url(
            client_id=self._client_id,
            redirect_uri=flow.redirect_uri,
            code_challenge=challenge,
            state=state,
        )

    async def _listen_for_callback(self, flow: _PendingFlow, flow_id: str) -> int:
        """绑定 OAuth 重定向端口，并暂存浏览器带回的 code。

                端口不能随意选：客户端的重定向 URI 白名单只含
                :data:`CALLBACK_PORTS`，因此走 API 自身端口的路径不是选项，
                而这个短生命周期 socket 是。
        """

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                response = await read_callback(
                    reader, flow, callback_path=_CALLBACK_PATH, event="chatgpt_oauth"
                )
                writer.write(response)
                await writer.drain()
            except Exception:  # pragma: no cover —— 死掉的 socket 不得杀死流程
                log.warning("chatgpt_oauth.callback_handler_failed", exc_info=True)
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

        try:
            server, port = await bind_loopback_listener(handle, ports=CALLBACK_PORTS)
        except OAuthLoginError as exc:
            raise ChatGptLoginError(
                exc.code,
                f"port {CALLBACK_PORTS[0]} is in use; sign in with a device code instead",
            ) from exc
        flow.closers.append(server)
        return port

    # --- 轮询 ----------------------------------------------------------------

    async def poll(self, flow_id: str) -> dict[str, object]:
        """把流程推进一步并报告它当前所处位置。"""
        flow = self._flow(flow_id)
        if flow.error:
            # 监听器已无东西可捕获——现在释放端口，
            # 而不是等 15 分钟清扫，否则下一次登录绑不上它。
            flow.shutdown()
            return {"status": "error", "message": flow.error}
        if flow.tokens is not None:
            return self._ready(flow)

        try:
            if flow.mode == "device":
                await self._poll_device(flow)
            else:
                await self._poll_browser(flow)
        except ChatGptOAuthError as exc:
            flow.error = exc.message
            flow.shutdown()
            return {"status": "error", "code": exc.code, "message": exc.message}

        if flow.tokens is None:
            return {"status": "pending"}
        flow.shutdown()
        return self._ready(flow)

    async def _poll_device(self, flow: _PendingFlow) -> None:
        if flow.device is None:  # pragma: no cover —— 每个设备流程都会设置
            raise ChatGptLoginError("UNKNOWN_FLOW", "the sign-in carries no device code")
        async with self._http() as client:
            approved = await device_poll_once(client, device=flow.device)
            if approved is None:
                return
            code, verifier = approved
            flow.tokens = await exchange_code(
                client,
                client_id=self._client_id,
                code=code,
                redirect_uri=device_redirect_uri(),
                code_verifier=verifier,
            )

    async def _poll_browser(self, flow: _PendingFlow) -> None:
        if flow.callback_code is None or flow.code_verifier is None or flow.redirect_uri is None:
            return
        async with self._http() as client:
            flow.tokens = await exchange_code(
                client,
                client_id=self._client_id,
                code=flow.callback_code,
                redirect_uri=flow.redirect_uri,
                code_verifier=flow.code_verifier,
            )

    # --- 完成 ----------------------------------------------------------------

    async def finish(
        self, flow_id: str, *, credential_mode: CredentialMode, model: str
    ) -> LLMConfig:
        """把已批准的会话持久化为工作区活跃的 LLM 配置。"""
        flow = self._flow(flow_id)
        tokens = flow.tokens
        if tokens is None:
            raise ChatGptLoginError("NOT_APPROVED", "the sign-in has not been approved yet")

        service = LLMConfigService(self._session, self._ctx)
        if credential_mode == "api_key":
            if tokens.id_token is None:
                raise ChatGptLoginError(
                    "NO_ID_TOKEN", "the sign-in returned no id token to exchange for an api key"
                )
            async with self._http() as client:
                api_key = await exchange_for_api_key(
                    client, client_id=self._client_id, id_token=tokens.id_token
                )
            row = await service.set_config(
                provider="openai",
                model=model,
                api_key=api_key,
                config={},
                auth_method=AUTH_METHOD_API_KEY,
                audit_action="llm_config.oauth_login",
            )
        else:
            row = await service.set_config(
                provider=CHATGPT_PROVIDER,
                model=model,
                api_key=None,
                config={},
                auth_method=AUTH_METHOD_OAUTH,
                oauth_tokens=_stored(tokens),
                audit_action="llm_config.oauth_login",
            )

        self.cancel(flow_id)
        return row

    def cancel(self, flow_id: str) -> None:
        """丢弃一个流程并释放其监听器。未知 id 为空转。"""
        _drop(flow_id)

    # --- 令牌续期 ------------------------------------------------------------

    async def ensure_fresh(self, config: LLMConfig) -> StoredOAuthTokens | None:
        """刷新已到期或临近到期的订阅凭证。

                返回可用的令牌集，对 API 密钥配置返回 ``None``。在读取路径上调用，
                而非在后台作业中：无人使用其令牌的工作区没什么
                值得刷新。
        """
        stored = config.oauth_tokens
        if stored is None:
            return None
        if not needs_refresh(stored.expires_at):
            return stored

        async with self._http() as client:
            merged = await refresh_stored(client, stored, client_id=self._client_id)
        await self._llm.update(
            config.id, LLMConfigUpdate(oauth_tokens_encrypted=merged.model_dump_json())
        )
        await self._session.commit()
        return merged

    # --- 辅助函数 ------------------------------------------------------------

    def _flow(self, flow_id: str) -> _PendingFlow:
        _prune()
        flow = _FLOWS.get(flow_id)
        # 该存储与其他每个服务商的登录共用，因此类型
        # 检查是阻止别的服务商的流程 id 落在这里的唯一手段。
        if not isinstance(flow, _PendingFlow) or flow.workspace_id != self._ctx.workspace_id:
            raise ChatGptLoginError("UNKNOWN_FLOW", "no such sign-in, or it has expired")
        return flow

    def _describe(self, flow_id: str, flow: _PendingFlow) -> dict[str, object]:
        described: dict[str, object] = {"flow_id": flow_id, "mode": flow.mode}
        if flow.device is not None:
            described["verification_url"] = flow.device.verification_url
            described["user_code"] = flow.device.user_code
            described["interval_s"] = flow.device.interval_s
        if flow.authorize_url is not None:
            described["authorize_url"] = flow.authorize_url
            described["interval_s"] = 2
        return described

    def _ready(self, flow: _PendingFlow) -> dict[str, object]:
        tokens = flow.tokens
        account = tokens.email if tokens is not None else None
        return {"status": "ready", "account": account}

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, transport=self._transport)


def _stored(tokens: OAuthTokens) -> StoredOAuthTokens:
    return StoredOAuthTokens(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        id_token=tokens.id_token,
        expires_at=tokens.expires_at,
        account_id=tokens.account_id,
        email=tokens.email,
    )
