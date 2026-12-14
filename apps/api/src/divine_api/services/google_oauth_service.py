"""使用 Google 登录——工作区 LLM 配置的登录编排。

与 :mod:`divine_api.services.chatgpt_oauth_service` 相同的三步舞
——``start`` 交给浏览器要打开的东西，``poll`` 等待批准，
``finish`` 存储结果——只是走另一组传输方式，因为
Google 的流程没有设备码。

* ``browser``——回环重定向，占用任意空闲的临时端口。仅当
  点击的人与 API 进程在同一台机器上时可用。
* ``paste``——其他一切部署的回退。浏览器被送到
  同一个回环 URL，无人应答，用户把地址栏内容
  复制回 Divine。Google 的设备流程在这里无法替代：它只
  允许 openid/email/profile、Drive 与 YouTube 作用域，而本登录
  需要 ``cloud-platform``。

``auto`` 对 localhost 请求选 ``browser``，否则选 ``paste``。

已完成的登录存到 ``google-vertex`` 名下：令牌认证调用方，
而他们指定的项目与区域构成端点。协议本身位于
:mod:`divine_core.google_oauth`；本模块只承载状态机、
持久化与审计轨迹。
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
from divine_core.code_assist import (
    CODE_ASSIST_PROVIDER,
    fetch_available_models,
    resolve_account,
    variant,
)
from divine_core.google_oauth import (
    CLOUD_PLATFORM_SCOPES,
    GoogleOAuthError,
    GoogleProject,
    build_authorize_url,
    exchange_code,
    list_projects,
    loopback_redirect_uri,
    parse_callback_url,
)
from divine_core.llm_credentials import GOOGLE_VERTEX_PROVIDER, vertex_openai_base_url
from divine_core.oauth import OAuthTokens, StoredOAuthTokens, generate_pkce
from divine_db.models.llm_config import AUTH_METHOD_OAUTH

from divine_api.services.llm_config_service import LLMConfigService
from divine_api.services.oauth_flows import (
    FLOWS,
    OAuthLoginError,
    PendingFlow,
    bind_loopback_listener,
    drop,
    prune,
    read_callback,
)
from divine_api.settings import get_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_db.models.llm_config import LLMConfig

    from divine_api.deps.scope import TenantContext

log = structlog.get_logger(__name__)

LoginMode = Literal["auto", "browser", "paste"]
#: 一次完成的 Google 登录用于什么。两者都能到 Gemini；区别在于
#: 谁付费，以及用户需要提供什么。
GoogleBackend = Literal["code_assist", "vertex"]

_HTTP_TIMEOUT = 30.0
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", ""})
#: Google 重定向到回环根路径，而不是我们指定的路径。
_CALLBACK_PATH = "/"


class GoogleLoginError(OAuthLoginError):
    """登录步骤失败。``code`` 是面向 API 的错误码。"""


@dataclass
class _PendingFlow(PendingFlow):
    """一次 Google 登录。``paste`` 模式不开启监听，因此没有端口。"""

    mode: Literal["browser", "paste"] = "browser"
    #: 本次登录是为哪个 Code Assist 产品发起的（若有）。在 ``finish``
    #: 时读回：服务按请求重建，不会记住。
    variant_key: str | None = None


class GoogleOAuthService:
    """按工作区作用域的「使用 Google 登录」流程。"""

    def __init__(
        self,
        session: AsyncSession,
        ctx: TenantContext,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        variant_key: str | None = None,
    ) -> None:
        self._session = session
        self._ctx = ctx
        self._variant_key = variant_key
        if variant_key is None:
            # 部署自带的 Google 客户端，Vertex 与 Code
            # Assist 共用——作用域相同，因此一次授权覆盖两者。
            settings = get_settings()
            self._client_id = settings.llm_google_oauth_client_id
            self._client_secret = settings.llm_google_oauth_client_secret or None
            self._scopes: tuple[str, ...] = CLOUD_PLATFORM_SCOPES
        else:
            # Antigravity 注册自己的客户端，并要求两个 Gemini CLI
            # 不需要的作用域，因此它不能搭上面那次登录。
            spec = variant(variant_key)
            settings = get_settings()
            # 已内置一个客户端；环境变量对为注册了自己客户端的运营者
            # 覆盖它，因此它被最先读取而非最后。
            self._client_id = settings.llm_antigravity_oauth_client_id or spec.client_id
            self._client_secret = (
                settings.llm_antigravity_oauth_client_secret or spec.client_secret or None
            )
            self._scopes = spec.scopes
        # 只有测试会传传输实现；生产与真实签发方对话。
        self._transport = transport

    # --- 启动 ---------------------------------------------------------------

    async def start(self, *, mode: LoginMode, request_host: str) -> dict[str, object]:
        """开始一次登录并返回 UI 需要展示给用户的内容。"""
        prune()
        if not self._client_id:
            raise GoogleLoginError(
                "OAUTH_CLIENT_UNSET",
                "no Google OAuth client is configured for this deployment",
            )
        resolved = self._resolve_mode(mode, request_host)
        flow_id = secrets.token_urlsafe(16)
        flow = _PendingFlow(
            workspace_id=self._ctx.workspace_id,
            started_at=datetime.now(tz=UTC),
            mode=resolved,
            variant_key=self._variant_key,
        )

        verifier, challenge = generate_pkce()
        flow.state = secrets.token_urlsafe(16)
        flow.code_verifier = verifier
        if resolved == "browser":
            port = await self._listen_for_callback(flow)
        else:
            # 没有任何东西会应答它，但重定向 URI 仍必须与
            # 签发 code 时的一致，因此它固定并复用。
            port = _PASTE_PORT
        flow.redirect_uri = loopback_redirect_uri(port)
        flow.authorize_url = build_authorize_url(
            client_id=self._client_id,
            redirect_uri=flow.redirect_uri,
            code_challenge=challenge,
            state=flow.state,
            scopes=self._scopes,
        )

        FLOWS[flow_id] = flow
        return self._describe(flow_id, flow)

    def _resolve_mode(self, mode: LoginMode, request_host: str) -> Literal["browser", "paste"]:
        """``auto`` 需要重定向落在调用方自己的机器上。"""
        if mode != "auto":
            return mode
        host = request_host.split(":", 1)[0].strip().lower()
        return "browser" if host in _LOCAL_HOSTS else "paste"

    async def _listen_for_callback(self, flow: _PendingFlow) -> int:
        """绑定一个临时回环端口，并暂存浏览器带回的 code。

                与 ChatGPT 不同，这里没有端口白名单要满足：桌面应用
                客户端接受 127.0.0.1 上任意端口，因此这里不会有「被占用」的情况。
        """

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                response = await read_callback(
                    reader, flow, callback_path=_CALLBACK_PATH, event="google_oauth"
                )
                writer.write(response)
                await writer.drain()
            except Exception:  # pragma: no cover —— 死掉的 socket 不得杀死流程
                log.warning("google_oauth.callback_handler_failed", exc_info=True)
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

        server, port = await bind_loopback_listener(handle)
        flow.closers.append(server)
        return port

    # --- 轮询 ----------------------------------------------------------------

    async def poll(self, flow_id: str) -> dict[str, object]:
        """把流程推进一步并报告它当前所处位置。"""
        flow = self._flow(flow_id)
        if flow.error:
            # 监听器已无东西可捕获——现在释放端口，
            # 而不是留到清扫时，否则下一次登录会漏掉一个 socket。
            flow.shutdown()
            return {"status": "error", "message": flow.error}
        if flow.tokens is not None:
            return self._ready(flow)
        if flow.callback_code is None:
            return {"status": "pending"}

        try:
            await self._exchange(flow, flow.callback_code)
        except GoogleOAuthError as exc:
            flow.error = exc.message
            flow.shutdown()
            return {"status": "error", "code": exc.code, "message": exc.message}

        flow.shutdown()
        return self._ready(flow)

    async def submit_callback_url(self, flow_id: str, *, url: str) -> dict[str, object]:
        """接受用户粘贴的 URL 并兑换它携带的 code。"""
        flow = self._flow(flow_id)
        if flow.state is None:  # pragma: no cover —— 每个流程都会设置
            raise GoogleLoginError("UNKNOWN_FLOW", "the sign-in carries no state")
        try:
            code = parse_callback_url(url, expected_state=flow.state)
            await self._exchange(flow, code)
        except GoogleOAuthError as exc:
            flow.error = exc.message
            raise GoogleLoginError(exc.code, exc.message) from exc
        return self._ready(flow)

    async def _exchange(self, flow: _PendingFlow, code: str) -> None:
        if flow.code_verifier is None or flow.redirect_uri is None:  # pragma: no cover
            raise GoogleLoginError("UNKNOWN_FLOW", "the sign-in is missing its PKCE state")
        async with self._http() as client:
            flow.tokens = await exchange_code(
                client,
                client_id=self._client_id,
                client_secret=self._client_secret,
                code=code,
                redirect_uri=flow.redirect_uri,
                code_verifier=flow.code_verifier,
            )

    async def projects(self, flow_id: str) -> list[GoogleProject]:
        """已批准登录可见的 GCP 项目。

                在流程中途从流程持有的令牌读取：``finish`` 之前不持久化，
                而项目正是 ``finish`` 需要的东西之一。
        """
        flow = self._flow(flow_id)
        if flow.tokens is None:
            raise GoogleLoginError("NOT_APPROVED", "the sign-in has not been approved yet")
        async with self._http() as client:
            return await list_projects(client, access_token=flow.tokens.access_token)

    async def models(self, flow_id: str) -> list[str]:
        """已批准账号可调用的模型，用于模型选择器。

                仅对 Code Assist 后端有意义；Vertex 在别处发布其目录。
                列表不可读时返回空，由 UI 去询问。
        """
        tokens = self._approved(flow_id)
        spec = variant(self._flow(flow_id).variant_key or CODE_ASSIST_PROVIDER)
        async with self._http() as client:
            return await fetch_available_models(client, access_token=tokens.access_token, spec=spec)

    # --- 完成 ----------------------------------------------------------------

    async def finish(
        self,
        flow_id: str,
        *,
        model: str,
        backend: GoogleBackend = "vertex",
        variant_key: str | None = None,
        project: str = "",
        location: str = "",
    ) -> LLMConfig:
        """把已批准的会话持久化为工作区活跃的 LLM 配置。

                ``code_assist`` 不向用户索要任何东西：项目从账号
                发现。``vertex`` 需要调用方收集的项目与区域，
                因为其端点由它们构建。
        """
        tokens = self._approved(flow_id)

        if backend == "code_assist":
            spec = variant(variant_key or self._flow(flow_id).variant_key or CODE_ASSIST_PROVIDER)
            async with self._http() as client:
                account = await resolve_account(client, access_token=tokens.access_token, spec=spec)
            provider = spec.provider
            config: dict[str, object] = {"project": account.project_id, "tier": account.tier_id}
        else:
            provider = GOOGLE_VERTEX_PROVIDER
            config = {
                "base_url": vertex_openai_base_url(project=project, location=location),
                "gcp_project": project,
                "gcp_location": location,
            }

        service = LLMConfigService(self._session, self._ctx)
        row = await service.set_config(
            provider=provider,
            model=model,
            api_key=None,
            config=config,
            auth_method=AUTH_METHOD_OAUTH,
            oauth_tokens=StoredOAuthTokens(
                access_token=tokens.access_token,
                refresh_token=tokens.refresh_token,
                id_token=tokens.id_token,
                expires_at=tokens.expires_at,
                email=tokens.email,
            ),
            audit_action="llm_config.oauth_login",
        )
        self.cancel(flow_id)
        return row

    def _approved(self, flow_id: str) -> OAuthTokens:
        """已批准流程的令牌集，或一个具名拒绝。"""
        flow = self._flow(flow_id)
        tokens = flow.tokens
        if tokens is None:
            raise GoogleLoginError("NOT_APPROVED", "the sign-in has not been approved yet")
        if tokens.refresh_token is None:
            # 没有它的话，凭证会在一小时后失效且无路可回，
            # 那会表现成工作区坏掉，而不是登录失败。
            raise GoogleLoginError(
                "NO_REFRESH_TOKEN",
                "Google returned no refresh token; revoke Divine's access and sign in again",
            )
        return tokens

    def cancel(self, flow_id: str) -> None:
        """丢弃一个流程并释放其监听器。未知 id 为空转。"""
        drop(flow_id)

    # --- 辅助函数 ------------------------------------------------------------

    def _flow(self, flow_id: str) -> _PendingFlow:
        prune()
        flow = FLOWS.get(flow_id)
        # 该存储与其他每个服务商的登录共用，因此类型
        # 检查是阻止别的服务商的流程 id 落在这里的唯一手段。
        if not isinstance(flow, _PendingFlow) or flow.workspace_id != self._ctx.workspace_id:
            raise GoogleLoginError("UNKNOWN_FLOW", "no such sign-in, or it has expired")
        return flow

    def _describe(self, flow_id: str, flow: _PendingFlow) -> dict[str, object]:
        return {
            "flow_id": flow_id,
            "mode": flow.mode,
            "authorize_url": flow.authorize_url,
            "interval_s": 2,
        }

    def _ready(self, flow: _PendingFlow) -> dict[str, object]:
        tokens = flow.tokens
        return {
            "status": "ready",
            "email": tokens.email if tokens else None,
            "has_refresh_token": bool(tokens and tokens.refresh_token),
        }

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, transport=self._transport)


#: paste 流程固定的重定向端口。没有东西绑定它——它只需在
#: 授权与兑换时是同一个值。
_PASTE_PORT = 8765
