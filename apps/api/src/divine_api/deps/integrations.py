"""FastAPI 依赖：共享的适配器与通知器工厂注册表，以及保存前工厂。

两个注册表：

* :func:`get_adapter_registry`——缺陷跟踪系统单例（Jira / Linear / GitHub），按进程构建一次并挂在 ``app.state.adapter_registry``。
* :func:`get_notifier_factories`——按行构造的通知器工厂（Slack），挂在 ``app.state.notifier_factories``。

另有一对可选的保存前工厂，供 M1d-19 的 ``/integrations/jira|github/test-connection`` 接口使用：

* :func:`get_pre_save_jira_factory` / :func:`get_pre_save_github_factory`——接收请求体中的凭据字典、返回临时 :class:`IssueTrackerAdapter` 实例的可调用对象。真实的 ``jirac-mcp`` / ``github-mcp-server`` 适配器接线在 PR-12 / PR-14 落地；在那之前它们解析为 ``None``（路由返回 501），除非测试通过 ``app.dependency_overrides`` 注入。

这些 DI 辅助函数在 ``app.state.*`` 已填充（lifespan 已跑）时返回它，否则回落到导入期单例 / ``None``，使未进入 lifespan 就构建应用的测试仍可工作。
"""

from __future__ import annotations

from typing import Protocol

from fastapi import Request
from divine_shared.domain.enums import IntegrationKind

from divine_api.integrations.base import IssueTrackerAdapter
from divine_api.integrations.registry import (
    AdapterRegistry,
    NotifierFactory,
    adapter_registry,
    notifier_factories,
)


def get_adapter_registry(request: Request) -> AdapterRegistry:
    """返回挂在 ``app.state.adapter_registry`` 上的 :class:`AdapterRegistry`。

    若 lifespan 尚未填充 ``app.state``（例如构建应用但未进入 lifespan 的测试），回落到模块级单例。返回该单例始终安全，因为注册都发生在启动阶段、先于任何请求到达。
    """
    stashed = getattr(request.app.state, "adapter_registry", None)
    if isinstance(stashed, AdapterRegistry):
        return stashed
    return adapter_registry


def get_notifier_factories(request: Request) -> dict[IntegrationKind, NotifierFactory]:
    """返回挂在 ``app.state.notifier_factories`` 上的通知器工厂映射。

    语义与 :func:`get_adapter_registry` 一致——lifespan 未运行时回落到导入期的模块级字典。目前只注册了 Slack 一种通知器（M1d-15）；PR-17+ 会加入 PagerDuty / Teams。
    """
    stashed = getattr(request.app.state, "notifier_factories", None)
    if isinstance(stashed, dict):
        return stashed
    return notifier_factories


class PreSaveTestFactory(Protocol):
    """从原始凭据构建临时 :class:`IssueTrackerAdapter` 的可调用对象。

    供 ``POST /integrations/jira|github/test-connection`` 在持久化集成记录之前校验凭据。该工厂接收请求体字段组成的 ``dict[str, str]``（例如 ``jira_url`` / ``jira_email`` / ``jira_token``），返回一个 ``test_connection`` 已按所给凭据接好的适配器实例。所用传输（MCP 子进程、httpx 客户端）的创建与销毁由工厂自己负责——路由只调用 ``test_connection`` 然后丢弃。
    """

    def __call__(self, body: dict[str, str]) -> IssueTrackerAdapter: ...


def get_pre_save_jira_factory(request: Request) -> PreSaveTestFactory | None:
    """从 ``app.state.pre_save_jira_factory`` 返回 Jira 保存前测试工厂。

    未接线时返回 ``None``（路由 → 501 INTEGRATION_KIND_UNSUPPORTED）。PR-12（M1d-12 JiraAdapter）在 lifespan 中接线；测试直接通过 ``app.dependency_overrides`` 注入。
    """
    return getattr(request.app.state, "pre_save_jira_factory", None)


def get_pre_save_github_factory(request: Request) -> PreSaveTestFactory | None:
    """从 ``app.state.pre_save_github_factory`` 返回 GitHub 保存前测试工厂。

    未接线时返回 ``None``（路由 → 501）。PR-14（M1d-14 GitHubAdapter）在 lifespan 中接线；测试直接注入。
    """
    return getattr(request.app.state, "pre_save_github_factory", None)
