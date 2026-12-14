"""工作区 LLM 配置——设置 → LLM。

接口面（docs/API.md §3.14）：

* ``GET    /workspaces/:id/llm-config``        —— 当前配置，密钥已脱敏
* ``PUT    /workspaces/:id/llm-config``        —— 设置/轮换服务商 + 密钥（ADMIN+）
* ``POST   /workspaces/:id/llm-config/test``   —— 服务商往返健康检查
* ``DELETE /workspaces/:id/llm-config``        —— 清除配置（ADMIN+）
* ``GET    /workspaces/:id/llm-config/models`` —— 该服务商可请求的模型

写入路径会重算 ``workspace_capabilities``，使 ``GET /capabilities``
反映 LLM 就绪状态，并尽力发布一条 ``capability.changed`` WS 事件。
密钥只写：请求接受 ``apiKey``，响应只返回提示。
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import TYPE_CHECKING, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession
from divine_core.chatgpt_oauth import ChatGptOAuthError
from divine_core.code_assist import CODE_ASSIST_VARIANTS, fetch_available_models
from divine_core.google_oauth import GoogleOAuthError
from divine_core.llm_credentials import CredentialError
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.capabilities import llm_status
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.services.chatgpt_oauth_service import (
    ChatGptLoginError,
    ChatGptOAuthService,
    CredentialMode,
    LoginMode,
)
from divine_api.services.google_oauth_service import (
    GoogleBackend,
    GoogleOAuthService,
)
from divine_api.services.google_oauth_service import (
    LoginMode as GoogleLoginMode,
)
from divine_api.services.llm_config_service import (
    LLMConfigError,
    LLMConfigService,
    api_key_hint,
)
from divine_api.services.llm_credentials import resolve_for_config
from divine_api.services.model_catalog import MODEL_CATALOG
from divine_api.services.oauth_flows import OAuthLoginError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from divine_db.models.llm_config import LLMConfig

router = APIRouter(prefix="/api/v1", tags=["llm"])

_ADMIN_ROLES = {Role.ADMIN, Role.OWNER}
_NO_CONFIG = "no LLM config set for this workspace"
#: 读取模型列表不得让设置页卡住；策展表
#: 就在那里作为兜底。
_MODELS_TIMEOUT = 10.0


# --- 数据结构定义 ----------------------------------------------------------


class LLMConfigPublic(BaseModel):
    """当前配置，密钥脱敏为提示。"""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    provider: str
    model: str
    api_key_hint: str | None = Field(default=None, alias="apiKeyHint")
    config: dict[str, object] = Field(default_factory=dict)
    is_active: bool = Field(alias="isActive")
    status: str
    last_validated_at: str | None = Field(default=None, alias="lastValidatedAt")
    #: ``api_key`` 或 ``oauth``——该配置采用何种认证方式。
    auth_method: str = Field(alias="authMethod")
    #: 当配置来自 OAuth 登录时，已登录的 ChatGPT 账号。
    oauth_account: str | None = Field(default=None, alias="oauthAccount")


class LLMConfigWriteBody(BaseModel):
    """设置/轮换服务商 + 密钥。``apiKey`` 只写。"""

    model_config = ConfigDict(populate_by_name=True)

    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=120)
    api_key: str | None = Field(default=None, alias="apiKey", repr=False)
    config: dict[str, object] = Field(default_factory=dict)


class LLMTestError(BaseModel):
    code: str
    message: str


class LLMTestResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    ok: bool
    latency_ms: int = Field(default=0, alias="latencyMs")
    model_echo: str | None = Field(default=None, alias="modelEcho")
    error: LLMTestError | None = None


class LLMModelsResponse(BaseModel):
    provider: str
    models: list[dict[str, object]] = Field(default_factory=list)


class LoginStartBody(BaseModel):
    """``auto`` 在 localhost 上走浏览器重定向，其他环境走设备码。"""

    mode: LoginMode = "auto"


class LoginStart(BaseModel):
    """UI 需要展示的内容：一个待输入的验证码，或一个待打开的 URL。"""

    model_config = ConfigDict(populate_by_name=True)

    flow_id: str = Field(alias="flowId")
    mode: str
    verification_url: str | None = Field(default=None, alias="verificationUrl")
    user_code: str | None = Field(default=None, alias="userCode")
    authorize_url: str | None = Field(default=None, alias="authorizeUrl")
    #: UI 轮询之间应等待的秒数。
    interval_s: int = Field(default=5, alias="intervalS")


class LoginStatus(BaseModel):
    """用户批准之前为 ``pending``，之后为 ``ready``（或 ``error``）。"""

    status: str
    account: str | None = None
    code: str | None = None
    message: str | None = None


class GoogleLoginStartBody(BaseModel):
    """``auto`` 在 localhost 上走回环重定向，其他环境走粘贴。

    ``variant`` 指向一个注册了自己 OAuth 客户端的 Code Assist 产品
    ——Antigravity 就是如此，因此它无法搭普通的 Google 登录。
    """

    mode: GoogleLoginMode = "auto"
    variant: Literal["antigravity"] | None = None


class GoogleLoginStatus(BaseModel):
    """重定向落地之前为 ``pending``，之后为 ``ready``（或 ``error``）。"""

    model_config = ConfigDict(populate_by_name=True)

    status: str
    email: str | None = None
    has_refresh_token: bool = Field(default=False, alias="hasRefreshToken")
    code: str | None = None
    message: str | None = None


class GoogleCallbackBody(BaseModel):
    """用户在 ``paste`` 模式下从地址栏复制出来的 URL。"""

    model_config = ConfigDict(populate_by_name=True)

    callback_url: str = Field(alias="callbackUrl", min_length=1, max_length=4096)


class GoogleProjectOut(BaseModel):
    """已登录用户可选的某个 GCP 项目。"""

    model_config = ConfigDict(populate_by_name=True)

    project_id: str = Field(alias="projectId")
    name: str


class GoogleProjectsResponse(BaseModel):
    """列表读不到时为空——此时 UI 会要求输入项目 id。"""

    projects: list[GoogleProjectOut] = Field(default_factory=list)


class GoogleLoginFinishBody(BaseModel):
    """已批准的登录用来做什么。

    ``code_assist`` 不需要别的——项目从账号中发现。
    ``vertex`` 需要构造其端点所用的项目与区域，
    因此只有它才要求填这两项。
    """

    model_config = ConfigDict(populate_by_name=True)

    model: str = Field(min_length=1, max_length=120)
    backend: GoogleBackend = "vertex"
    project: str = Field(default="", max_length=120, alias="gcpProject")
    location: str = Field(default="", max_length=64, alias="gcpLocation")

    @model_validator(mode="after")
    def _vertex_needs_a_target(self) -> GoogleLoginFinishBody:
        if self.backend == "vertex" and not (self.project.strip() and self.location.strip()):
            raise ValueError("vertex requires gcpProject and gcpLocation")
        return self


class LoginFinishBody(BaseModel):
    """``api_key`` 用于换取平台密钥；``subscription`` 保留令牌。"""

    model_config = ConfigDict(populate_by_name=True)

    credential_mode: CredentialMode = Field(alias="credentialMode")
    model: str = Field(min_length=1, max_length=120)


@contextmanager
def _login_errors() -> Iterator[None]:
    """把登录 / 协议失败映射为带专属错误码的 422。"""
    try:
        yield
    except (ChatGptLoginError, ChatGptOAuthError, OAuthLoginError, GoogleOAuthError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


def _to_public(row: LLMConfig) -> LLMConfigPublic:
    tokens = row.oauth_tokens
    return LLMConfigPublic(
        id=row.id,
        provider=row.provider,
        model=row.model,
        api_key_hint=api_key_hint(row.api_key_encrypted),
        config=dict(row.config_json or {}),
        is_active=row.is_active,
        status=llm_status(row).value,
        last_validated_at=row.last_validated_at.isoformat() if row.last_validated_at else None,
        auth_method=row.auth_method,
        oauth_account=tokens.email if tokens is not None else None,
    )


async def _publish_capability_changed(
    request: Request, workspace_id: str, llm_status_value: str
) -> None:
    """尽力发布 ``capability.changed`` WS 事件。绝不把异常抛进请求。"""
    redis = getattr(request.app.state, "ws_redis", None)
    publish = getattr(redis, "publish", None)
    if publish is None:
        return
    payload = json.dumps({"event": "capability.changed", "data": {"llmStatus": llm_status_value}})
    try:
        await publish(f"workspace:{workspace_id}", payload)
    except Exception:
        return


# --- 路由 -----------------------------------------------------------------


@router.get("/workspaces/{workspaceId}/llm-config", response_model=LLMConfigPublic)
async def get_llm_config(
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> LLMConfigPublic:
    """返回当前 LLM 配置（密钥已脱敏）。未设置时 404。"""
    row = await LLMConfigService(session, ctx).get_active()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NO_CONFIG)
    return _to_public(row)


@router.put("/workspaces/{workspaceId}/llm-config", response_model=LLMConfigPublic)
async def put_llm_config(
    body: LLMConfigWriteBody,
    request: Request,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> LLMConfigPublic:
    """设置/轮换服务商 + 密钥，然后重算能力（M3-3）。"""
    service = LLMConfigService(session, ctx)
    try:
        row = await service.set_config(
            provider=body.provider, model=body.model, api_key=body.api_key, config=body.config
        )
    except LLMConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    status_str = "ready" if row.last_validated_at is not None else "validation_required"
    await _publish_capability_changed(request, ctx.workspace_id, status_str)
    return _to_public(row)


@router.post("/workspaces/{workspaceId}/llm-config/test", response_model=LLMTestResult)
async def test_llm_config(
    request: Request,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> LLMTestResult:
    """对已保存的当前服务商往返一次 1-token 补全。"""
    ok, latency, echo, code, msg = await LLMConfigService(session, ctx).test_connection()
    if ok:
        await _publish_capability_changed(request, ctx.workspace_id, "ready")
        return LLMTestResult(ok=True, latency_ms=latency, model_echo=echo)
    return LLMTestResult(
        ok=False,
        latency_ms=latency,
        error=LLMTestError(code=code or "PROVIDER_ERROR", message=msg or ""),
    )


@router.delete("/workspaces/{workspaceId}/llm-config", status_code=status.HTTP_204_NO_CONTENT)
async def delete_llm_config(
    request: Request,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """清除当前配置。未设置时 404。"""
    cleared = await LLMConfigService(session, ctx).clear_config()
    if not cleared:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NO_CONFIG)
    await _publish_capability_changed(request, ctx.workspace_id, "not_configured")


@router.post("/workspaces/{workspaceId}/llm-config/chatgpt/login", response_model=LoginStart)
async def start_chatgpt_login(
    body: LoginStartBody,
    request: Request,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> LoginStart:
    """发起 Sign in with ChatGPT 流程，并返回要展示给用户的内容。"""
    service = ChatGptOAuthService(session, ctx)
    with _login_errors():
        started = await service.start(mode=body.mode, request_host=request.url.hostname or "")
    return LoginStart.model_validate(started)


@router.get(
    "/workspaces/{workspaceId}/llm-config/chatgpt/login/{flowId}", response_model=LoginStatus
)
async def poll_chatgpt_login(
    flowId: str,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> LoginStatus:
    """把流程推进一步：用户批准之前为 ``pending``。"""
    service = ChatGptOAuthService(session, ctx)
    with _login_errors():
        state = await service.poll(flowId)
    return LoginStatus.model_validate(state)


@router.post(
    "/workspaces/{workspaceId}/llm-config/chatgpt/login/{flowId}/finish",
    response_model=LLMConfigPublic,
)
async def finish_chatgpt_login(
    flowId: str,
    body: LoginFinishBody,
    request: Request,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> LLMConfigPublic:
    """把已批准的登录存为当前配置，然后刷新层级。"""
    service = ChatGptOAuthService(session, ctx)
    with _login_errors():
        row = await service.finish(flowId, credential_mode=body.credential_mode, model=body.model)
    await _publish_capability_changed(request, ctx.workspace_id, "validation_required")
    return _to_public(row)


@router.delete(
    "/workspaces/{workspaceId}/llm-config/chatgpt/login/{flowId}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def cancel_chatgpt_login(
    flowId: str,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """放弃某个流程并释放其回调监听。"""
    ChatGptOAuthService(session, ctx).cancel(flowId)


@router.post("/workspaces/{workspaceId}/llm-config/google/login", response_model=LoginStart)
async def start_google_login(
    body: GoogleLoginStartBody,
    request: Request,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> LoginStart:
    """发起 Sign in with Google 流程并返回要打开的 URL。"""
    service = GoogleOAuthService(session, ctx, variant_key=body.variant)
    with _login_errors():
        started = await service.start(mode=body.mode, request_host=request.url.hostname or "")
    return LoginStart.model_validate(started)


@router.get(
    "/workspaces/{workspaceId}/llm-config/google/login/{flowId}",
    response_model=GoogleLoginStatus,
)
async def poll_google_login(
    flowId: str,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> GoogleLoginStatus:
    """把流程推进一步：重定向落地之前为 ``pending``。"""
    service = GoogleOAuthService(session, ctx)
    with _login_errors():
        state = await service.poll(flowId)
    return GoogleLoginStatus.model_validate(state)


@router.post(
    "/workspaces/{workspaceId}/llm-config/google/login/{flowId}/callback",
    response_model=GoogleLoginStatus,
)
async def submit_google_callback(
    flowId: str,
    body: GoogleCallbackBody,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> GoogleLoginStatus:
    """接受粘贴进来的回调 URL——回环无法直达时的兜底方式。"""
    service = GoogleOAuthService(session, ctx)
    with _login_errors():
        state = await service.submit_callback_url(flowId, url=body.callback_url)
    return GoogleLoginStatus.model_validate(state)


@router.get(
    "/workspaces/{workspaceId}/llm-config/google/login/{flowId}/projects",
    response_model=GoogleProjectsResponse,
)
async def list_google_projects(
    flowId: str,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> GoogleProjectsResponse:
    """已批准的登录能看到的 GCP 项目，供项目选择器使用。"""
    service = GoogleOAuthService(session, ctx)
    with _login_errors():
        found = await service.projects(flowId)
    return GoogleProjectsResponse(
        projects=[GoogleProjectOut(project_id=p.project_id, name=p.name) for p in found]
    )


@router.get(
    "/workspaces/{workspaceId}/llm-config/google/login/{flowId}/models",
    response_model=LLMModelsResponse,
)
async def list_google_login_models(
    flowId: str,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> LLMModelsResponse:
    """已登录的 Code Assist 账号可调用的模型。读不到时为空。"""
    service = GoogleOAuthService(session, ctx)
    with _login_errors():
        found = await service.models(flowId)
    return LLMModelsResponse(provider="google-codeassist", models=[{"id": m} for m in found])


@router.post(
    "/workspaces/{workspaceId}/llm-config/google/login/{flowId}/finish",
    response_model=LLMConfigPublic,
)
async def finish_google_login(
    flowId: str,
    body: GoogleLoginFinishBody,
    request: Request,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> LLMConfigPublic:
    """把已批准的登录存为当前配置，然后刷新层级。"""
    service = GoogleOAuthService(session, ctx)
    with _login_errors():
        row = await service.finish(
            flowId,
            model=body.model,
            backend=body.backend,
            project=body.project,
            location=body.location,
        )
    await _publish_capability_changed(request, ctx.workspace_id, "validation_required")
    return _to_public(row)


@router.delete(
    "/workspaces/{workspaceId}/llm-config/google/login/{flowId}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def cancel_google_login(
    flowId: str,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """放弃某个流程并释放其回调监听。"""
    GoogleOAuthService(session, ctx).cancel(flowId)


@router.get("/workspaces/{workspaceId}/llm-config/models", response_model=LLMModelsResponse)
async def list_llm_models(
    provider: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> LLMModelsResponse:
    """列出 ``provider``（查询参数）可请求的模型。

    Code Assist 账号有自己的授权模型清单，而 Antigravity 的清单
    变化足够频繁，策展表在两次发布之间就会过期——因此
    有账号登录时直接问账号，而该表是读取失败或尚未配置任何东西
    时的兜底。
    """
    key = provider.strip().lower()
    curated = MODEL_CATALOG.get(key, [])
    if key not in CODE_ASSIST_VARIANTS:
        return LLMModelsResponse(provider=provider, models=curated)

    config = await LLMConfigService(session, ctx).get_active()
    if config is None or config.provider.strip().lower() != key:
        return LLMModelsResponse(provider=provider, models=curated)
    try:
        credential = await resolve_for_config(session, config)
        async with httpx.AsyncClient(timeout=_MODELS_TIMEOUT) as client:
            found = await fetch_available_models(
                client, access_token=credential.api_key or "", spec=CODE_ASSIST_VARIANTS[key]
            )
    except (CredentialError, httpx.HTTPError):
        # 无法解析凭证这件事，应该暴露在用户正试图**使用**它的
        # 地方，而不是设置页的模型下拉框上。
        found = []
    if not found:
        return LLMModelsResponse(provider=provider, models=curated)
    named = {str(m["id"]): m for m in curated}
    return LLMModelsResponse(
        provider=provider,
        models=[named.get(model_id, {"id": model_id, "name": model_id}) for model_id in found],
    )
