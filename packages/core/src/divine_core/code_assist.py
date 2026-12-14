"""Code Assist —— 通过登录、而非密钥到达的 Google 后端。

两个产品落在同一套协议上，Divine 把它们当作一个适配器 +
一张变体表，而不是两套实现：

* **Gemini Code Assist**，Gemini CLI 与之对话的东西。
* **Antigravity**，Google 的代理化 IDE。同样的 OAuth、同样的 onboarding 调用，
  自己的客户端注册、两个额外 scope，以及不同的服务主机。

这条路的意义在于：它什么都不问用户。Vertex 需要 GCP
项目，因为它的端点由项目构造；而这里的 ``load_code_assist``
发现账号已有的项目，``onboard_user`` 在没有项目时开通一个。
这就是登录 Gemini CLI 从不索要项目的原因。

两个端点都不是有文档的公开 API。它们是这些厂商自家客户端
使用的接口，用那些客户端的凭证到达 —— 与 :mod:`divine_core.chatgpt_oauth` 里的
ChatGPT 后端同一站位，也是 UI
要带一条风险提示的原因。

线上格式，供需要构造它的服务商参考::

    POST {api_endpoint}/v1internal:generateContent
    POST {api_endpoint}/v1internal:streamGenerateContent?alt=sse
    {"project": "...", "model": "...", "request": {<GenerateContentRequest>}}

Antigravity 在 ``project`` 旁边加上 ``userAgent``/``requestType``；它们放在
:attr:`CodeAssistVariant.envelope_extra` 里，使服务商保持变体无关。
"""

from __future__ import annotations

import os

import platform
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel

from divine_core.google_oauth import DEFAULT_CLIENT_ID, DEFAULT_CLIENT_SECRET

if TYPE_CHECKING:
    import httpx

#: Gemini Code Assist 的服务商键，Gemini CLI 用的就是它。
CODE_ASSIST_PROVIDER: Final = "google-codeassist"
#: Antigravity（Google 的代理化 IDE）的服务商键。
ANTIGRAVITY_PROVIDER: Final = "antigravity"

_LOAD_PATH: Final = "/v1internal:loadCodeAssist"
_ONBOARD_PATH: Final = "/v1internal:onboardUser"
_MODELS_PATH: Final = "/v1internal:fetchAvailableModels"
#: onboarding 是长时间运行操作；要轮询它，而不是假定已完成。
_ONBOARD_ATTEMPTS: Final = 10
_ONBOARD_INTERVAL_S: Final = 5.0
#: 从未使用过该产品的账号回答 loadCodeAssist 时给出的状态，
#: 而不是 200-无项目。onboarding 正是清除它们的动作。
_NOT_ONBOARDED: Final = frozenset({403, 404})
_DEFAULT_TIER: Final = "legacy-tier"

#: Gemini Code Assist 的主机，也是未指定主机的变体的默认值。
CLOUDCODE_ENDPOINT: Final = "https://cloudcode-pa.googleapis.com"

# Antigravity 的客户端是内置的，和 Gemini CLI 的一样。
#
# 它曾因出处理由被压着没放：Google 公开了 Gemini CLI 的
# 客户端本身，而 Antigravity 没有发布可比的东西。实践
# 上这导致该服务商无法到达，而按名字拒绝的登录
# 就不算一个服务商。
#
# 这两个值都不构成要紧意义上的密钥：这是一个 Google
# 已安装应用客户端，设计上就是公开的 —— Google 的文档说明这类客户端的
# secret 并非机密 —— 真正保障流程的是 PKCE。
# 同一对值早已发布在公开仓库 `can1357/oh-my-pi` 里。
#
# ``DIVINE_LLM_ANTIGRAVITY_OAUTH_CLIENT_ID`` / ``_SECRET`` 仍可覆盖，供
# 更愿意注册自己客户端的运维使用。
ANTIGRAVITY_CLIENT_ID: Final = os.getenv("DIVINE_LLM_ANTIGRAVITY_OAUTH_CLIENT_ID", "")
ANTIGRAVITY_CLIENT_SECRET: Final = os.getenv("DIVINE_LLM_ANTIGRAVITY_OAUTH_CLIENT_SECRET", "")


class CodeAssistError(Exception):
    """Code Assist onboarding 的某一步失败了。``code`` 是面向 API 的码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CodeAssistVariant:
    """Code Assist 协议上的一个产品。

    ``api_endpoint`` 是该产品的服务地址 —— onboarding、模型
    列表与补全都一样。它不共享：Antigravity 在它自己的主机上
    作答，而通过 Gemini Code Assist 的主机去驱动它的 onboarding
    会把账号开通到错误的地方。
    """

    provider: str
    client_id: str
    client_secret: str
    scopes: tuple[str, ...]
    api_endpoint: str
    user_agent: str
    #: 该变体在 ``project`` 与 ``model`` 之外发送的信封字段。
    envelope_extra: dict[str, str] = field(default_factory=dict)
    #: onboarding 元数据里的 ``ideType``，标识调用方客户端。
    #: Gemini CLI 用数字，Antigravity 用具名枚举 —— 端点
    #: 接受它所冒充的客户端发送的那种形式。
    ide_type: int | str = 9
    #: 被拒绝的 ``loadCodeAssist`` 是否意味着「从未 onboard」而不是
    #: 「不被允许」。只有 Antigravity 对首次账号这样作答；
    #: 对 Gemini Code Assist 而言，拒绝就是拒绝，必须暴露出来。
    onboard_when_denied: bool = False


_GOOGLE_SCOPES: Final = (
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
)

CODE_ASSIST_VARIANTS: Final[dict[str, CodeAssistVariant]] = {
    CODE_ASSIST_PROVIDER: CodeAssistVariant(
        provider=CODE_ASSIST_PROVIDER,
        # 与 Vertex 登录使用的是同一个 Gemini CLI 客户端。
        client_id=DEFAULT_CLIENT_ID,
        client_secret=DEFAULT_CLIENT_SECRET,
        scopes=_GOOGLE_SCOPES,
        api_endpoint=CLOUDCODE_ENDPOINT,
        user_agent="GeminiCLI/1.0.0 (divine)",
    ),
    ANTIGRAVITY_PROVIDER: CodeAssistVariant(
        provider=ANTIGRAVITY_PROVIDER,
        client_id=ANTIGRAVITY_CLIENT_ID,
        client_secret=ANTIGRAVITY_CLIENT_SECRET,
        # Antigravity 要求 Gemini CLI 没有的两个 scope。
        scopes=(
            *_GOOGLE_SCOPES,
            "https://www.googleapis.com/auth/cclog",
            "https://www.googleapis.com/auth/experimentsandconfigs",
        ),
        # 它自己的服务主机 —— onboarding 和模型列表也走这里。
        api_endpoint="https://daily-cloudcode-pa.googleapis.com",
        # 服务主机会把 User-Agent 与它期望的客户端做匹配；
        # 泛化的 UA 会得到 403，哪怕凭证本身有效。
        user_agent=(
            "antigravity/hub/2.8.0 (aidev_client; os_type=darwin; arch=arm64; cl=963137146)"
        ),
        envelope_extra={"userAgent": "antigravity", "requestType": "agent"},
        ide_type="ANTIGRAVITY",
        onboard_when_denied=True,
    ),
}


class CodeAssistAccount(BaseModel):
    """onboarding 最终确定的东西：计费项目，以及允许的层级。"""

    project_id: str
    tier_id: str = _DEFAULT_TIER


def variant(provider: str) -> CodeAssistVariant:
    """返回 ``provider`` 对应的变体；没有则抛出。"""
    found = CODE_ASSIST_VARIANTS.get(provider.strip().lower())
    if found is None:
        raise CodeAssistError("UNKNOWN_VARIANT", f"no Code Assist variant for {provider!r}")
    return found


def client_metadata(spec: CodeAssistVariant) -> dict[str, int | str]:
    """onboarding 调用用来标识调用方的 ``ClientMetadata``。

    ``platform`` 在厂商自己的 protobuf 里是数字枚举；下面的
    映射就是其客户端使用的那个。未识别的主机上报 ``0``，
    端点接受它。
    """
    system = platform.system().lower()
    machine = platform.machine().lower()
    arm = machine in {"arm64", "aarch64"}
    if system == "darwin":
        platform_enum = 2 if arm else 1
    elif system == "linux":
        platform_enum = 4 if arm else 3
    elif system == "windows":
        platform_enum = 5
    else:
        platform_enum = 0
    metadata: dict[str, int | str] = {
        "ideType": spec.ide_type,
        "platform": platform_enum,
        "pluginType": 2,
    }
    return metadata


def _headers(access_token: str, spec: CodeAssistVariant) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "User-Agent": spec.user_agent,
        "x-request-source": "local",
    }


def _project_of(raw: object) -> str | None:
    """``cloudaicompanionProject`` 有时是字符串，有时是对象。"""
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    if isinstance(raw, dict):
        value = raw.get("id")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


async def load_code_assist(
    client: httpx.AsyncClient,
    *,
    access_token: str,
    spec: CodeAssistVariant,
    endpoint: str | None = None,
) -> tuple[str | None, str]:
    """为已登录账号返回 ``(project_id, tier_id)``。

    账号还没有 Code Assist 项目时 ``project_id`` 为 ``None``；
    :func:`onboard_user` 会开通一个。

    当变体设置了 ``onboard_when_denied`` 时，403/404 也按同样方式
    解读：该产品对从未 onboard 的账号用拒绝作答，而不是
    200-无项目，暴露它会让每次首次登录都失败。
    没有该标志的变体仍把拒绝当作拒绝。
    """
    response = await client.post(
        f"{(endpoint or spec.api_endpoint).rstrip('/')}{_LOAD_PATH}",
        headers=_headers(access_token, spec),
        json={"metadata": client_metadata(spec)},
    )
    if spec.onboard_when_denied and response.status_code in _NOT_ONBOARDED:
        return None, _DEFAULT_TIER
    if response.status_code >= 400:
        raise CodeAssistError(
            "LOAD_FAILED", f"loadCodeAssist returned status {response.status_code}"
        )
    try:
        parsed = response.json()
    except ValueError as exc:
        raise CodeAssistError("BAD_RESPONSE", "loadCodeAssist returned non-JSON") from exc
    body: dict[str, object] = parsed if isinstance(parsed, dict) else {}

    tier_id = _DEFAULT_TIER
    tiers = body.get("allowedTiers")
    if isinstance(tiers, list):
        for tier in tiers:
            if isinstance(tier, dict) and tier.get("isDefault") and isinstance(tier.get("id"), str):
                tier_id = str(tier["id"]).strip()
                break

    return _project_of(body.get("cloudaicompanionProject")), tier_id


async def onboard_user(
    client: httpx.AsyncClient,
    *,
    access_token: str,
    spec: CodeAssistVariant,
    tier_id: str = _DEFAULT_TIER,
    endpoint: str | None = None,
    attempts: int = _ONBOARD_ATTEMPTS,
    sleep_s: float = _ONBOARD_INTERVAL_S,
) -> str:
    """开通一个 Code Assist 项目并返回其 id。

    长时间运行操作：首次调用通常回答 ``done: false``，因此
    会一直重发直到稳定。把首次回复当最终结果，就会
    交回空的项目 id 并在第一次补全时失败。
    """
    import asyncio

    for attempt in range(attempts):
        response = await client.post(
            f"{(endpoint or spec.api_endpoint).rstrip('/')}{_ONBOARD_PATH}",
            headers=_headers(access_token, spec),
            json={"tierId": tier_id, "metadata": client_metadata(spec)},
        )
        if response.status_code >= 400:
            raise CodeAssistError(
                "ONBOARD_FAILED", f"onboardUser returned status {response.status_code}"
            )
        try:
            parsed = response.json()
        except ValueError as exc:
            raise CodeAssistError("BAD_RESPONSE", "onboardUser returned non-JSON") from exc
        body: dict[str, object] = parsed if isinstance(parsed, dict) else {}

        if body.get("done") is True:
            inner = body.get("response")
            project = _project_of(
                inner.get("cloudaicompanionProject") if isinstance(inner, dict) else None
            )
            if project is None:
                raise CodeAssistError(
                    "ONBOARD_NO_PROJECT", "onboarding finished without naming a project"
                )
            return project

        if attempt + 1 < attempts:
            await asyncio.sleep(sleep_s)

    raise CodeAssistError("ONBOARD_TIMEOUT", "onboarding did not finish; sign in again")


async def resolve_account(
    client: httpx.AsyncClient,
    *,
    access_token: str,
    spec: CodeAssistVariant,
    endpoint: str | None = None,
    sleep_s: float = _ONBOARD_INTERVAL_S,
) -> CodeAssistAccount:
    """发现账号的项目；若它没有则开通一个。"""
    project_id, tier_id = await load_code_assist(
        client, access_token=access_token, spec=spec, endpoint=endpoint
    )
    if project_id is None:
        project_id = await onboard_user(
            client,
            access_token=access_token,
            spec=spec,
            tier_id=tier_id,
            endpoint=endpoint,
            sleep_s=sleep_s,
        )
    return CodeAssistAccount(project_id=project_id, tier_id=tier_id)


async def fetch_available_models(
    client: httpx.AsyncClient,
    *,
    access_token: str,
    spec: CodeAssistVariant,
    endpoint: str | None = None,
) -> list[str]:
    """列出该账号可调用的模型 id，最新的界面优先。

    返回 ``[]`` 而不是抛异常：已经成功的登录不能
    因为读不到模型列表而失败，调用方会退回到
    让用户手输一个。

    响应形状没有公开文档。模型条目见过用 ``name`` 和
    ``modelId`` 作键的，因此两者都接受，无法识别的条目
    直接跳过而不去猜。
    """
    import httpx as _httpx

    try:
        response = await client.post(
            f"{(endpoint or spec.api_endpoint).rstrip('/')}{_MODELS_PATH}",
            headers=_headers(access_token, spec),
            json={"metadata": client_metadata(spec)},
        )
    except _httpx.HTTPError:
        return []
    if response.status_code >= 400:
        return []
    try:
        parsed = response.json()
    except ValueError:
        return []
    if not isinstance(parsed, dict):
        return []

    models: list[str] = []
    for raw in parsed.get("models") or []:
        if isinstance(raw, str) and raw.strip():
            models.append(raw.strip())
            continue
        if not isinstance(raw, dict):
            continue
        for key in ("modelId", "name", "model"):
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                # 有些界面会把 id 限定成 "models/<id>"。
                models.append(value.strip().removeprefix("models/"))
                break
    # 去重但保留顺序：同一个模型可能出现在
    # 多个条目里。
    return list(dict.fromkeys(models))
