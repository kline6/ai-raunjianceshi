""":class:`~divine_api.integrations.slack_adapter.SlackAdapter` 适配器的测试（M1d-15）。

覆盖范围：

* :meth:`test_connection` 会 POST 一条 "Divine connection test" 消息 → 200，
  返回 ``ConnectionTestResult(ok=True)``。
* :meth:`send_notification` 渲染 Block Kit 载荷，其中包含缺陷公共 id + 严重性 emoji
  + 回链，并把它包在一个颜色与严重性匹配的 attachment 里。
* HTTP 错误转换：200 → 成功，非 200 → AdapterRemoteError，
  超时 → AdapterTimeoutError。
* 严重性颜色矩阵 —— 每个 Severity 都映射到规范十六进制色值。
* Webhook URL 解析：缺失 secret / 坏 JSON / 缺失键都会
  以 ``AdapterRemoteError`` 暴露（由 ARQ 任务的 retry 策略捕获）。
* 模块级注册：SlackAdapter 满足 NotifierAdapter
  协议，lifespan 会在 ``IntegrationKind.SLACK`` 下注册它。

我们直接测试适配器（不使用 FastAPI 应用），因此测试保持快速且不需要 Postgres 测试容器；适配器唯一的合作者是注入的 ``httpx.AsyncClient``，我们使用 ``respx`` 驱动它。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx
from divine_api.integrations.base import (
    AdapterRemoteError,
    AdapterTimeoutError,
    ConnectionTestResult,
    DefectEvent,
    NotificationResult,
    NotifierAdapter,
)
from divine_api.integrations.registry import NotifierFactory, notifier_factories
from divine_api.integrations.slack_adapter import (
    DEFAULT_WEBHOOK_TIMEOUT_SECONDS,
    SEVERITY_COLOR,
    SlackAdapter,
    build_defect_blocks,
)
from divine_db.models.integration import Integration
from divine_shared.domain.enums import DiagnosisKind, IntegrationKind, Severity

_WEBHOOK_URL = "https://hooks.slack.com/services/T00000/B00000/XXXXXXXXXXXX"


def _make_integration(secrets_json: str | None = None) -> Integration:
    """使用给定的密文数据包构建内存中的集成行。

    适配器从不接触数据库；我们直接将 ``secrets_encrypted`` 设置为 JSON 明文（即 ``EncryptedBytes`` 列类型在加载后解密并返回的内容），因此这些测试不需要实际的 ``DIVINE_ENCRYPTION_KEY``。
    """
    integration = Integration(
        id="int_slack_1",
        workspace_id="ws_1",
        kind=IntegrationKind.SLACK,
        name="Slack Webhook",
        config={"divine_base_url": "https://divine.example.com"},
        secrets_encrypted=(
            secrets_json if secrets_json is not None else json.dumps({"webhook_url": _WEBHOOK_URL})
        ),
        status="active",
    )
    return integration


def _make_event(
    *,
    severity: Severity = Severity.HIGH,
    diagnosis: DiagnosisKind = DiagnosisKind.REGRESSION,
    run_id: str | None = "run_42",
    test_case: str | None = "TC-7",
) -> DefectEvent:
    return DefectEvent(
        defect_id="defc_1",
        defect_public_id="DEF-42",
        title="Login form rejects valid credentials",
        severity=severity,
        diagnosis_kind=diagnosis,
        workspace_id="ws_1",
        run_id=run_id,
        test_case_public_id=test_case,
        divine_base_url=None,
    )


# ---------------------------------------------------------------------------
# 协议成员资格 + 注册绑定
# ---------------------------------------------------------------------------


def test_slack_adapter_satisfies_notifier_protocol() -> None:
    """``@runtime_checkable`` 协议成员身份让 registry 的 isinstance 保持一致."""
    integration = _make_integration()
    # 无需等待构建客户端 —— 我们从未发出请求，因此只需满足协议成员资格检查即可使用原始构建。
    # 导入 :mod:`divine_api.main` 不会自动运行生命周期，但生命周期代码路径是唯一注册 Slack 的方式。运行一个微小的生命周期以确认。
    client = httpx.AsyncClient()
    adapter = SlackAdapter(integration, client)
    assert isinstance(adapter, NotifierAdapter)
    assert adapter.kind is IntegrationKind.SLACK


def test_notifier_factory_registry_round_trip() -> None:
    """注册 + 获取 + 调用工厂生成一个配置好的 SlackAdapter."""
    factories: dict[IntegrationKind, NotifierFactory] = {IntegrationKind.SLACK: SlackAdapter}

    factory = factories[IntegrationKind.SLACK]
    integration = _make_integration()
    client = httpx.AsyncClient()
    adapter = factory(integration, client)
    assert isinstance(adapter, SlackAdapter)
    assert adapter.integration is integration


def test_module_singleton_has_slack_after_lifespan() -> None:
    """在 API 生命周期运行一次后，模块级字典中已注册 SLACK。

    烟雾测试以验证 :mod:`divine_api.main` 实际上连接了工厂而不是仅仅导入它。
    """
    # 导入 :mod:`divine_api.main` 不会自动运行生命周期。
    # 但只有 lifespan 代码路径会注册 Slack。运行一个
    # 小型的 lifespan 确认一下。
    import asyncio

    from asgi_lifespan import LifespanManager
    from divine_api.main import create_app

    async def _go() -> None:
        app = create_app()
        async with LifespanManager(app):
            assert IntegrationKind.SLACK in notifier_factories
            assert IntegrationKind.SLACK in app.state.notifier_factories

    asyncio.run(_go())


# ---------------------------------------------------------------------------
# Block Kit 消息体结构
# ---------------------------------------------------------------------------


def test_build_defect_blocks_header_carries_severity_emoji_and_public_id() -> None:
    event = _make_event(severity=Severity.CRITICAL)
    blocks = build_defect_blocks(event, divine_base_url="https://app.example")

    assert blocks[0]["type"] == "header"
    header_text = blocks[0]["text"]["text"]
    # 严重级别为 Critical 时使用了火 emoji，遵循 SEVERITY_EMOJI 规则。
    assert ":fire:" in header_text
    assert "[DEF-42]" in header_text
    assert "Login form" in header_text


def test_build_defect_blocks_section_fields_include_severity_and_diagnosis() -> None:
    event = _make_event(severity=Severity.HIGH, diagnosis=DiagnosisKind.FLAKE)
    blocks = build_defect_blocks(event, divine_base_url="https://app.example")

    section = next(b for b in blocks if b["type"] == "section")
    field_texts = [f["text"] for f in section["fields"]]
    assert any("Severity" in t and "HIGH" in t for t in field_texts)
    assert any("Diagnosis" in t and "Flaky" in t for t in field_texts)
    # 测试用例的公共 ID 也会显示。
    assert any("Test case" in t and "TC-7" in t for t in field_texts)
    # 当同时提供 run_id 和 base_url 时，运行链接也会显示。
    assert any("Run" in t and "run_42" in t for t in field_texts)


def test_build_defect_blocks_no_run_link_when_base_url_missing() -> None:
    event = _make_event(run_id="run_42")
    blocks = build_defect_blocks(event, divine_base_url=None)

    section = next(b for b in blocks if b["type"] == "section")
    field_texts = [f["text"] for f in section["fields"]]
    assert not any("Run" in t for t in field_texts)


def test_build_defect_blocks_context_block_links_to_defect_page() -> None:
    event = _make_event()
    blocks = build_defect_blocks(event, divine_base_url="https://app.example/")
    context = next(b for b in blocks if b["type"] == "context")
    rendered = context["elements"][0]["text"]
    # 末尾的斜杠被移除，缺陷页面通过深链接访问。
    assert "https://app.example/defects/DEF-42" in rendered
    assert "View defect DEF-42" in rendered


# ---------------------------------------------------------------------------
# 严重级别颜色矩阵
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("severity", "expected"),
    [
        (Severity.LOW, "#9CA3AF"),
        (Severity.MEDIUM, "#FBBF24"),
        (Severity.HIGH, "#F87171"),
        (Severity.CRITICAL, "#DC2626"),
    ],
)
def test_severity_color_matrix(severity: Severity, expected: str) -> None:
    assert SEVERITY_COLOR[severity] == expected


# ---------------------------------------------------------------------------
# test_connection 成功路径
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_test_connection_posts_blocks_to_webhook_url_and_returns_ok() -> None:
    integration = _make_integration()

    async with httpx.AsyncClient() as client:
        adapter = SlackAdapter(integration, client)
        with respx.mock(assert_all_called=True) as router:
            route = router.post(_WEBHOOK_URL).respond(200, text="ok")
            result = await adapter.test_connection()

        assert isinstance(result, ConnectionTestResult)
        assert result.ok is True
        assert result.error is None
        # 恰好一个 POST 请求。
        assert route.call_count == 1
        # 请求体携带了一条“神圣连接测试”的消息。
        body = json.loads(route.calls[0].request.content)
        assert "blocks" in body
        first_block_text = body["blocks"][0]["text"]["text"]
        assert "Divine connection test" in first_block_text


@pytest.mark.asyncio
async def test_test_connection_returns_error_on_non_200() -> None:
    integration = _make_integration()

    async with httpx.AsyncClient() as client:
        adapter = SlackAdapter(integration, client)
        with respx.mock() as router:
            router.post(_WEBHOOK_URL).respond(404, text="channel_not_found")
            result = await adapter.test_connection()

        assert result.ok is False
        assert result.error is not None
        assert "channel_not_found" in result.error


@pytest.mark.asyncio
async def test_test_connection_returns_error_when_secrets_missing() -> None:
    # 没有任何秘密 blob。
    integration = _make_integration(secrets_json="")

    async with httpx.AsyncClient() as client:
        adapter = SlackAdapter(integration, client)
        result = await adapter.test_connection()

    assert result.ok is False
    assert result.error is not None


# ---------------------------------------------------------------------------
# send_notification
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_notification_posts_attachment_with_severity_color() -> None:
    integration = _make_integration()
    event = _make_event(severity=Severity.CRITICAL)

    async with httpx.AsyncClient() as client:
        adapter = SlackAdapter(integration, client)
        with respx.mock(assert_all_called=True) as router:
            route = router.post(_WEBHOOK_URL).respond(200, text="ok")
            result = await adapter.send_notification(
                event,
                config={"divine_base_url": "https://app.example"},
                secrets={"webhook_url": _WEBHOOK_URL},
            )

        assert isinstance(result, NotificationResult)
        assert result.sent is True
        body = json.loads(route.calls[0].request.content)
        # 包裹在附件中（因为设置了颜色）。
        assert "attachments" in body
        attachment = body["attachments"][0]
        assert attachment["color"] == "#DC2626"  # CRITICAL
        # 块在包裹后仍然存活。
        assert any(b["type"] == "header" for b in attachment["blocks"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("severity", "expected_color"),
    [
        (Severity.LOW, "#9CA3AF"),
        (Severity.MEDIUM, "#FBBF24"),
        (Severity.HIGH, "#F87171"),
        (Severity.CRITICAL, "#DC2626"),
    ],
)
async def test_send_notification_severity_color_round_trip(
    severity: Severity, expected_color: str
) -> None:
    integration = _make_integration()
    event = _make_event(severity=severity)

    async with httpx.AsyncClient() as client:
        adapter = SlackAdapter(integration, client)
        with respx.mock() as router:
            route = router.post(_WEBHOOK_URL).respond(200, text="ok")
            await adapter.send_notification(
                event,
                config={},
                secrets={"webhook_url": _WEBHOOK_URL},
            )
        body = json.loads(route.calls[0].request.content)
        assert body["attachments"][0]["color"] == expected_color


@pytest.mark.asyncio
async def test_send_notification_non_200_raises_remote_error() -> None:
    integration = _make_integration()
    event = _make_event()

    async with httpx.AsyncClient() as client:
        adapter = SlackAdapter(integration, client)
        with respx.mock() as router:
            router.post(_WEBHOOK_URL).respond(429, text="rate_limited")
            with pytest.raises(AdapterRemoteError) as excinfo:
                await adapter.send_notification(
                    event,
                    config={},
                    secrets={"webhook_url": _WEBHOOK_URL},
                )
        assert "429" in str(excinfo.value)


@pytest.mark.asyncio
async def test_send_notification_timeout_raises_timeout_error() -> None:
    integration = _make_integration()
    event = _make_event()

    async with httpx.AsyncClient() as client:
        adapter = SlackAdapter(integration, client)
        with respx.mock() as router:
            router.post(_WEBHOOK_URL).mock(side_effect=httpx.ReadTimeout("slow"))
            with pytest.raises(AdapterTimeoutError):
                await adapter.send_notification(
                    event,
                    config={},
                    secrets={"webhook_url": _WEBHOOK_URL},
                )


@pytest.mark.asyncio
async def test_send_notification_missing_webhook_url_in_secrets_raises() -> None:
    integration = _make_integration()
    event = _make_event()

    async with httpx.AsyncClient() as client:
        adapter = SlackAdapter(integration, client)
        with pytest.raises(AdapterRemoteError):
            await adapter.send_notification(event, config={}, secrets={})


@pytest.mark.asyncio
async def test_send_notification_request_uses_default_timeout() -> None:
    """烟雾测试：以文档中规定的10秒超时执行POST请求."""
    integration = _make_integration()
    event = _make_event()
    captured: dict[str, Any] = {}

    class _CapturingClient:
        async def post(
            self,
            url: str,
            *,
            json: dict[str, Any],
            timeout: float,  # noqa: ASYNC109 — httpx 参数名，不是取消预算
        ) -> httpx.Response:
            captured["url"] = url
            captured["timeout"] = timeout
            captured["json"] = json
            return httpx.Response(200, text="ok")

    adapter = SlackAdapter(integration, _CapturingClient())  # type: ignore[arg-type]
    await adapter.send_notification(
        event,
        config={},
        secrets={"webhook_url": _WEBHOOK_URL},
    )
    assert captured["url"] == _WEBHOOK_URL
    assert captured["timeout"] == DEFAULT_WEBHOOK_TIMEOUT_SECONDS
