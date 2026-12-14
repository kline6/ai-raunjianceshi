"""针对 :mod:`apps.api.tests.e2e.test_auto_defect_e2e`（M1d-29）的端到端范围固定桩。重用了 :mod:`apps.api.tests.conftest` 中的会话范围 pgvector 测试容器 + Alembic 应用到头部的数据库（通过 ``_database_url`` / ``api_db`` 固定桩）。以下的测试固定桩在 M1d-29 特定机制上叠加：

* ``mock_redis`` —— :mod:`fakeredis.aioredis.FakeRedis` 实例，由协调器发布者和运行 ARQ 任务副作用共享（每个任务使用 ``redis_client.publish`` 分发 ``integration.error`` 事件）。
* ``sync_arq_pool`` —— 一个记录 ARQ 池桩，其 ``enqueue_job`` 不通过真实的 ARQ 消息代理；而是直接在测试已连接的上下文中执行命名任务函数。让我们可以在不运行 ARQ 工作进程的情况下断言副作用（Jira 适配器被调用，Slack httpx 模拟被击中）。
* ``mock_slack_webhook`` —— :mod:`respx` 路由，拦截 Slack webhook POST 并返回 200；捕获请求体以进行断言。
* ``recording_jira_adapter`` —— 注册在进程范围 :data:`adapter_registry` 中的假 :class:`IssueTrackerAdapter`，使得 :func:`file_external_issue` ARQ 任务能够解析它（CI 镜像上没有真实的 ``jirac-mcp`` 二进制文件）。适配器记录每个 ``create_external_issue`` 调用，以便测试可以断言分类缺陷负载已到达“Jira”。

固定桩故意按函数范围（除 ``_database_url`` 外）定义，因为自动缺陷链会突变全局注册表（适配器 + 通知器工厂），我们不想一个参数化用例的状态泄漏到下一个用例中。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import pytest_asyncio
import respx
from fakeredis import aioredis as fake_aioredis
from redis.asyncio import Redis as AsyncRedis
from divine_api.integrations.base import (
    ConnectionTestResult,
    ExternalIssue,
    ExternalIssueInput,
)
from divine_api.integrations.registry import adapter_registry
from divine_shared.domain.enums import DefectStatus, IntegrationKind

# ---------------------------------------------------------------------------
# 记录型 ARQ 池 —— 内联分派入队的作业
# ---------------------------------------------------------------------------


JobFn = Callable[..., Awaitable[dict[str, object]]]


@dataclass
class RecordingArqPool:
    """ARQ 池的替身：用共享 ctx 内联执行入队的作业。

    生产中，自动缺陷提交器与 Slack / 外部 issue 的作业通过 ARQ 协作。E2E 想断言整条链路
    （缺陷已提交 → Slack 已 POST → Jira 已调用）而不启动真实的 ARQ worker。下面的池记录每次
    ``enqueue_job`` 调用，并**立即**用编排器正在使用的同一份 ``ctx`` dict 执行被指名的函数；
    这样作业看到的就是真实的 session_factory / redis / 适配器注册表。

    参数:
        ctx: 内联分派的函数收到的作业运行时上下文。调用方在调用编排器之前修改该 dict，
            以便作业能看到 ``session_factory``、``redis`` 等。
        functions: 作业名 → 协程的映射。未在此注册的作业会被记录但**不会**执行（用于断言
            自动缺陷提交器入队了预期的名字，而不真正触发副作用）。
    """

    ctx: dict[str, object]
    functions: dict[str, JobFn]
    enqueued: list[tuple[str, tuple[object, ...], dict[str, object]]] = field(default_factory=list)
    results: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    async def enqueue_job(self, name: str, *args: object, **kwargs: object) -> object:
        """记录然后立即执行作业。返回一个小型的占位句柄。"""
        self.enqueued.append((name, args, kwargs))
        fn = self.functions.get(name)
        if fn is None:
            return _RecordingJob(job_id=f"unrun-{len(self.enqueued)}")
        # ARQ 为需要重试感知的任务注入 ``job_try``；我们总是传递 1。
        # 内联执行框架中，终态重试分支永远不会触发。
        local_ctx = dict(self.ctx)
        local_ctx.setdefault("job_try", 1)
        result = await fn(local_ctx, *args, **kwargs)
        self.results.append((name, result))
        return _RecordingJob(job_id=f"job-{len(self.enqueued)}")


@dataclass
class _RecordingJob:
    """仅携带id的最小 :class:`arq.jobs.Job` 占位句柄。"""

    job_id: str


# ---------------------------------------------------------------------------
# 记录型 Jira 适配器
# ---------------------------------------------------------------------------


@dataclass
class RecordingJiraAdapter:
    """用于JIRA集成的伪造 :class:`IssueTrackerAdapter`。

    实际的M1d-12 `JiraAdapter` 会委托给捆绑的 `jirac-mcp` 命令行二进制文件；在CI中捆绑该二进制文件超出了M1d-29的范围。下面的记录器满足 :class:`IssueTrackerAdapter` 协议，并捕获每次 `create_external_issue` 的调用，以便端到端测试可以断言分类的REGRESSION缺陷是否成功传递。
    """

    kind: IntegrationKind = IntegrationKind.JIRA
    creates: list[ExternalIssueInput] = field(default_factory=list)
    raise_on_create: Exception | None = None

    async def test_connection(self) -> ConnectionTestResult:
        return ConnectionTestResult(ok=True, display_name="Recording Jira")

    async def create_external_issue(self, body: ExternalIssueInput) -> ExternalIssue:
        self.creates.append(body)
        if self.raise_on_create is not None:
            raise self.raise_on_create
        idx = len(self.creates)
        return ExternalIssue(
            external_id=f"100{idx}",
            external_key=f"PROJ-{idx}",
            external_url=f"https://jira.example/browse/PROJ-{idx}",
            external_status="To Do",
            raw_payload={"key": f"PROJ-{idx}", "id": f"100{idx}"},
        )

    async def update_external_issue(
        self, external_key: str, body: ExternalIssueInput
    ) -> ExternalIssue:
        # 未被自动缺陷链使用——为了协议完整性提供。
        return ExternalIssue(
            external_id="0",
            external_key=external_key,
            external_url=f"https://jira.example/browse/{external_key}",
            external_status="To Do",
            raw_payload={},
        )

    async def fetch_external_issue(self, external_key: str) -> ExternalIssue:
        # 未被自动缺陷链使用——为了协议完整性提供。
        return ExternalIssue(
            external_id="0",
            external_key=external_key,
            external_url=f"https://jira.example/browse/{external_key}",
            external_status="To Do",
            raw_payload={},
        )

    async def transition_status(self, external_key: str, new_status: DefectStatus) -> None:
        return None

    def map_external_status_to_defect_status(self, external_status: str) -> DefectStatus | None:
        return None


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def mock_redis() -> AsyncIterator[AsyncRedis]:
    """每个测试的 :class:`fakeredis.aioredis.FakeRedis` 用于发布者 + 作业。"""
    client = fake_aioredis.FakeRedis(decode_responses=False)
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture
def recording_jira_adapter() -> Iterator[RecordingJiraAdapter]:
    """在测试过程中注册一个伪造的Jira适配器。

    测试结束后会注销适配器，以防止泄漏记录器（注册表是一个模块级别的单例）。
    """
    adapter = RecordingJiraAdapter()
    adapter_registry.register(adapter)
    try:
        yield adapter
    finally:
        adapter_registry._by_kind.pop(IntegrationKind.JIRA, None)


@pytest.fixture
def slack_webhook_url() -> str:
    """用于模拟拦截的Canonical Slack webhook URL。"""
    return "https://hooks.slack.com/services/T_TEST/B_TEST/SECRET"


@pytest.fixture
def mock_slack_webhook(slack_webhook_url: str) -> Iterator[respx.MockRouter]:
    """拦截发送到Slack webhook URL的POST请求；在测试中断言请求体的结构。"""
    with respx.mock(assert_all_called=False) as router:
        router.post(slack_webhook_url).mock(
            return_value=httpx.Response(200, text="ok"),
        )
        yield router


@dataclass
class SlackBodyDecoder:
    """测试的小助手：解析最近POST到Slack的请求体为字典。"""

    router: respx.MockRouter

    def last_payload(self) -> dict[str, Any]:
        calls = self.router.calls
        if not calls:
            raise AssertionError("no Slack webhook calls recorded")
        request = calls[-1].request
        body = request.content
        if isinstance(body, (bytes, bytearray)):
            decoded = json.loads(body.decode())
        else:
            decoded = json.loads(body)
        if not isinstance(decoded, dict):
            raise AssertionError(f"expected JSON object body, got {type(decoded).__name__}")
        return decoded


@pytest.fixture
def slack_decoder(mock_slack_webhook: respx.MockRouter) -> SlackBodyDecoder:
    """方便的包装器，用于检查最近的Slack POST。"""
    return SlackBodyDecoder(router=mock_slack_webhook)
