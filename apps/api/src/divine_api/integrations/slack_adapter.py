"""Slack 通知器适配器——把 Block Kit 消息 POST 到 incoming webhook URL。

Slack 接成 :class:`NotifierAdapter`（而非 :class:`IssueTrackerAdapter`），因为 incoming webhook 既没有缺陷 id 语义，也没有状态流转语义——一次 POST 把 Block Kit 载荷丢到 webhook 所属频道，仅此而已。

线路细节（依据 Slack `chat.postMessage` 的 Block Kit 参考）：

* webhook URL 以 AES-GCM 加密存放于 ``integrations.secrets_encrypted``，是一个单键 JSON 字符串：``{"webhook_url": "https://hooks.slack.com/services/T.../B.../..."}``。
* :meth:`SlackAdapter.test_connection` 会发一条「Divine connection test」消息（Q9——有侵扰性，但前端在调用前会用对话框确认）。
* :meth:`SlackAdapter.send_notification` 构建规范的缺陷 Block Kit 载荷：头部带严重级别 emoji + 缺陷公开 id，正文段含标题 / 类别 / 严重级别 / 回链，颜色附件由 ``Severity`` 驱动（LOW / MEDIUM / HIGH / CRITICAL → ``#9CA3AF`` / ``#FBBF24`` / ``#F87171`` / ``#DC2626``）。

错误一律翻译成 :class:`AdapterError` 子类，使 ARQ 任务的 ``except AdapterError`` 重试判断只需处理一种类型：

* HTTP 超时 → :class:`AdapterTimeoutError`（ARQ 退避重试）。
* Slack 返回非 200 → :class:`AdapterRemoteError`（ARQ 重试；终态失败把 ``integration.status=error``）。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Final

import httpx
from divine_core.crypto import decrypt as crypto_decrypt
from divine_shared.domain.enums import DiagnosisKind, IntegrationKind, Severity

from divine_api.integrations.base import (
    AdapterRemoteError,
    AdapterTimeoutError,
    ConnectionTestResult,
    DefectEvent,
    NotificationResult,
)

if TYPE_CHECKING:
    from divine_db.models.integration import Integration


# Severity → Slack 附件颜色的十六进制值。Slack 会把附件左侧的色条渲染成该颜色，
# 这是 Block Kit 在不退到 `chat.postMessage` 本体（webhook 不支持
# reaction / thread）的前提下唯一能表达严重级别的视觉通道。
# 十六进制值刻意不从 `tailwind.config.ts` 取，因为 Slack 需要静态的
# 6 位 RGB 字符串，而不是 Tailwind 令牌。
SEVERITY_COLOR: Final[dict[Severity, str]] = {
    Severity.LOW: "#9CA3AF",
    Severity.MEDIUM: "#FBBF24",
    Severity.HIGH: "#F87171",
    Severity.CRITICAL: "#DC2626",
}

# Severity → 头部 emoji。与 SEVERITY_COLOR 保持同步，使
# 渲染出的 Slack 消息在两个视觉通道上讲同一个故事。
SEVERITY_EMOJI: Final[dict[Severity, str]] = {
    Severity.LOW: ":information_source:",
    Severity.MEDIUM: ":warning:",
    Severity.HIGH: ":rotating_light:",
    Severity.CRITICAL: ":fire:",
}

# 诊断标签 → Slack 正文段用的可读字符串。Slack
# 用户不认 `MANUAL_TRIAGE`——要展示 `Triage` 等。
# 枚举的规范来源是 `docs/DATA_MODEL.md §6`。
DIAGNOSIS_LABEL: Final[dict[DiagnosisKind, str]] = {
    DiagnosisKind.REGRESSION: "Regression",
    DiagnosisKind.FLAKE: "Flaky",
    DiagnosisKind.INFRA: "Infrastructure",
    DiagnosisKind.SPEC_DRIFT: "Spec drift",
    DiagnosisKind.MANUAL_TRIAGE: "Manual triage",
}


# Slack webhook POST 的按请求 HTTP 超时。Slack 公布的 SLA
# 是「< 5s p99」；10s 是安全余量，避免 ARQ 重试预算
# 把一次机会耗在一次慢往返上。
DEFAULT_WEBHOOK_TIMEOUT_SECONDS: Final[float] = 10.0


class SlackAdapter:
    """把 Block Kit 载荷 POST 到 Slack incoming webhook 的通知器适配器。

    按 :class:`Integration` 记录在 ARQ 任务内构造（因此各工作区不同的 webhook URL 是懒解密，绝不在模块导入期解密）。:class:`httpx.AsyncClient` 由外部注入，便于测试换成 ``respx`` 模拟传输。

    ``crypto_decrypt`` 可调用对象同样注入，使单元测试不必为每次调用串一个真实的 ``DIVINE_ENCRYPTION_KEY``——生产接线直接传 :func:`divine_core.crypto.decrypt`。
    """

    kind: IntegrationKind = IntegrationKind.SLACK

    def __init__(
        self,
        integration: Integration,
        http_client: httpx.AsyncClient,
        decrypt: Any = crypto_decrypt,
    ) -> None:
        self.integration = integration
        self._http = http_client
        # 为可测试性而注入；真实调用方传 :mod:`divine_core.crypto` 的模块级
        # ``decrypt``，它自己读取环境变量中的密钥。
        self._decrypt = decrypt

    # ------------------------------------------------------------------
    # 公开接口面（NotifierAdapter Protocol）
    # ------------------------------------------------------------------

    async def test_connection(self) -> ConnectionTestResult:
        """向已配置的 webhook 发送一条「Divine connection test」消息。

        响应为 200 时返回 ``ok=True`` 的 :class:`ConnectionTestResult`；任何失败（超时 / 非 200 / 密钥里的 JSON 损坏）都返回 ``ok=False`` 并带可读错误串，让前端就地渲染而不是把请求打成 500。
        """
        try:
            webhook_url = self._resolve_webhook_url()
        except (AdapterRemoteError, ValueError) as exc:
            return ConnectionTestResult(ok=False, error=str(exc))

        blocks = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        "*Divine connection test* — this message confirms the "
                        "incoming webhook is reachable. You can disconnect this "
                        "integration any time from Settings → Integrations."
                    ),
                },
            }
        ]
        try:
            await self._post_blocks(webhook_url, blocks=blocks, color=None)
        except AdapterTimeoutError as exc:
            return ConnectionTestResult(ok=False, error=f"Slack timeout: {exc}")
        except AdapterRemoteError as exc:
            return ConnectionTestResult(ok=False, error=f"Slack rejected webhook: {exc}")
        return ConnectionTestResult(ok=True, display_name="Slack Incoming Webhook")

    async def send_notification(
        self,
        event: DefectEvent,
        config: dict[str, Any],
        secrets: dict[str, Any],
    ) -> NotificationResult:
        """把 ``event`` 渲染成 Block Kit blocks 并 POST 到 webhook。

        ``config`` 可携带按集成的覆盖项，用于回链指向的 Divine base URL（``config["divine_base_url"]``）；事件里带有回落值。``secrets`` 是已解密的字典——调用方（ARQ 任务）只做一次 AES-GCM 解密，把明文字典交给适配器，适配器自己不持密钥。
        """
        webhook_url = secrets.get("webhook_url")
        if not isinstance(webhook_url, str) or not webhook_url:
            raise AdapterRemoteError(
                "Slack integration secrets missing required 'webhook_url' field"
            )

        base_url = config.get("divine_base_url") or event.divine_base_url
        blocks = build_defect_blocks(event, divine_base_url=base_url)
        color = SEVERITY_COLOR[event.severity]
        await self._post_blocks(webhook_url, blocks=blocks, color=color)
        # Slack incoming webhook 返回字面量 ``"ok"`` 作为响应体，不含
        # 消息 id，因此我们给 ``sent=True``，把 ``message_id``
        # 留在默认的 ``None``。
        return NotificationResult(sent=True)

    # ------------------------------------------------------------------
    # 内部辅助函数
    # ------------------------------------------------------------------

    def _resolve_webhook_url(self) -> str:
        """解密并解析 ``integration.secrets_encrypted`` → webhook URL。

        密钥格式不对（缺 blob、JSON 损坏、缺键）时抛 :class:`AdapterRemoteError`，使调用方可以转换成面向用户的错误信封而不泄露加密细节。解密错误刻意也重抛为 :class:`AdapterRemoteError`，因为运维唯一的修法是用新的 webhook 重新保存该集成。
        """
        raw = self.integration.secrets_encrypted
        if not raw:
            raise AdapterRemoteError("Slack integration is missing its webhook URL secret")
        try:
            # ``secrets_encrypted`` 经 ``EncryptedBytes`` SQLAlchemy 类型
            # 以 ``str`` 形式暴露，加载时透明解密。
            # 存储结构是 JSON 对象——我们在这里反序列化，
            # 而不是在适配器构造时反序列化，这样畸形记录只会在
            # 真正发通知时暴露（而不是启动时）。
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AdapterRemoteError("Slack integration secrets are not valid JSON") from exc
        if not isinstance(payload, dict):
            raise AdapterRemoteError(
                "Slack integration secrets must be a JSON object with 'webhook_url'"
            )
        webhook_url = payload.get("webhook_url")
        if not isinstance(webhook_url, str) or not webhook_url:
            raise AdapterRemoteError(
                "Slack integration secrets missing required 'webhook_url' field"
            )
        return webhook_url

    async def _post_blocks(
        self,
        webhook_url: str,
        *,
        blocks: list[dict[str, Any]],
        color: str | None,
    ) -> None:
        """把 ``blocks`` POST 到 webhook，并把 httpx 错误翻译成 AdapterError。

        Slack 接受顶层形式（``{"blocks": [...]}``）的 Block Kit 载荷，也接受包在附件里以便带色条的形式（``{"attachments": [{"color": "#...", "blocks": [...]}]}``）。凡设置了 ``color`` 就用附件形式，因为 incoming webhook 没有别的地方表达严重级别颜色；而发送纯确认消息（test_connection）时用顶层形式。
        """
        body: dict[str, Any]
        if color is None:
            body = {"blocks": blocks}
        else:
            body = {"attachments": [{"color": color, "blocks": blocks}]}
        try:
            response = await self._http.post(
                webhook_url,
                json=body,
                timeout=DEFAULT_WEBHOOK_TIMEOUT_SECONDS,
            )
        except httpx.TimeoutException as exc:
            raise AdapterTimeoutError(
                f"Slack webhook POST timed out after {DEFAULT_WEBHOOK_TIMEOUT_SECONDS}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise AdapterRemoteError(f"Slack webhook POST failed: {exc}") from exc

        if response.status_code != 200:
            # webhook 出错时 Slack 返回纯文本响应体（``invalid_token``、
            # ``channel_not_found`` 等）。把响应体暴露出来，使 ARQ 任务的
            # ``integration.error`` WS 事件能告诉运维确切原因。
            raise AdapterRemoteError(
                f"Slack webhook rejected payload: HTTP {response.status_code} {response.text!r}"
            )


def build_defect_blocks(
    event: DefectEvent,
    *,
    divine_base_url: str | None,
) -> list[dict[str, Any]]:
    """纯函数：为 ``event`` 构建 Block Kit 载荷。

    从 :class:`SlackAdapter` 里抽出来，使单元测试无需真实 HTTP 客户端即可断言 JSON 结构。共三个 block：

    1. Header——严重级别 emoji + ``[DEF-42] title``。
    2. Section——诊断类别、严重级别，以及指回 Divine 执行的链接（当 ``divine_base_url`` 与 ``event.run_id`` 都存在时）。
    3. Context——测试用例公开 id（若有）。

    block 列表刻意保持精简（≤ 3 个），使消息在移动端 Slack 上渲染整洁，也符合 Block Kit 隐含的字符预算。
    """
    severity = event.severity
    diagnosis_label = DIAGNOSIS_LABEL.get(event.diagnosis_kind, event.diagnosis_kind.value)
    emoji = SEVERITY_EMOJI[severity]

    header_text = f"{emoji} [{event.defect_public_id}] {event.title}"
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": header_text[:150],  # Block Kit 头部长度上限
                "emoji": True,
            },
        }
    ]

    section_fields: list[dict[str, str]] = [
        {"type": "mrkdwn", "text": f"*Severity*\n{severity.value}"},
        {"type": "mrkdwn", "text": f"*Diagnosis*\n{diagnosis_label}"},
    ]
    if event.test_case_public_id is not None:
        section_fields.append(
            {"type": "mrkdwn", "text": f"*Test case*\n{event.test_case_public_id}"}
        )
    if event.run_id is not None and divine_base_url:
        run_url = f"{divine_base_url.rstrip('/')}/runs/{event.run_id}"
        section_fields.append({"type": "mrkdwn", "text": f"*Run*\n<{run_url}|Open in Divine>"})

    blocks.append({"type": "section", "fields": section_fields})

    if divine_base_url:
        defect_url = f"{divine_base_url.rstrip('/')}/defects/{event.defect_public_id}"
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"<{defect_url}|View defect {event.defect_public_id}>",
                    }
                ],
            }
        )

    return blocks
