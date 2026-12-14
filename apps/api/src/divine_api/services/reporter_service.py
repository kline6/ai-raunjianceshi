"""Reporter 插件层（M9-2）。

定义了 :class:`ReporterBase` 协议，以及 XRay 与 qTest 的桩实现。
真实实现会 POST 到厂商 REST API；这些桩记录调用并返回
模拟成功结果，使插件契约在无外部依赖的情况下成立。

用法::

    from divine_api.services.reporter_registry import reporter_registry

    reporter = reporter_registry.get("xray")
    result = await reporter.report_run_result(
        run_id="...",
        project_key="MY",
        results=[...],
        config={"base_url": "https://...", "token": "..."},
    )
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import structlog

log = structlog.get_logger(__name__)


@dataclass
class RunStepResult:
    """传给 reporter 的、针对单个测试用例步骤的最小结果记录。"""

    step_id: str
    test_case_id: str
    outcome: str  # "PASS" | "FAIL" | "SKIP" | "ERROR"
    duration_ms: int | None = None
    error_message: str | None = None


@dataclass
class ReportSubmissionResult:
    """向外部系统提交执行报告的结果。"""

    success: bool
    external_id: str | None = None
    url: str | None = None
    error: str | None = None


@runtime_checkable
class ReporterBase(Protocol):
    """每个 reporter 插件都必须满足的协议。

        Reporter 无状态：所有按调用的上下文（凭证、项目键等）
        都经 ``config`` 传入。注册表为每个 reporter 名
        持有一个共享实例。
    """

    name: str

    async def report_run_result(
        self,
        run_id: str,
        project_key: str,
        results: list[RunStepResult],
        config: dict[str, str],
    ) -> ReportSubmissionResult:
        """把执行结果提交到外部测试管理系统。

                :param run_id: Divine 执行 ID。
                :param project_key: 外部系统中的目标项目键。
                :param results: 要上报的步骤级结果。
                :param config: Reporter 专属配置（base_url、token 等）。
                :returns: 提交结果。
        """
        ...


class XRayReporter:
    """XRay reporter 桩（M9-2）。

        生产实现会 POST 到 Xray REST API
        ``/rest/raven/1.0/import/execution``（Jira-Server）或
        ``/api/v2/import/execution``（Xray Cloud）。
    """

    name = "xray"

    async def report_run_result(
        self,
        run_id: str,
        project_key: str,
        results: list[RunStepResult],
        config: dict[str, str],
    ) -> ReportSubmissionResult:
        log.info(
            "reporter.xray.report_run_result",
            run_id=run_id,
            project_key=project_key,
            step_count=len(results),
            stub=True,
        )
        # 桩：模拟一次成功的 XRay 测试执行导入。
        return ReportSubmissionResult(
            success=True,
            external_id=f"XRAY-EXEC-{run_id[:8]}",
            url=config.get("base_url", "https://xray.example.com")
            + f"/rest/raven/1.0/import/execution/{run_id[:8]}",
        )


class QTestReporter:
    """qTest reporter 桩（M9-2）。

        生产实现会 POST 到 qTest Manager API
        ``/api/v3/projects/{projectId}/test-runs``。
    """

    name = "qtest"

    async def report_run_result(
        self,
        run_id: str,
        project_key: str,
        results: list[RunStepResult],
        config: dict[str, str],
    ) -> ReportSubmissionResult:
        log.info(
            "reporter.qtest.report_run_result",
            run_id=run_id,
            project_key=project_key,
            step_count=len(results),
            stub=True,
        )
        # 桩：模拟一次成功的 qTest 测试执行创建。
        return ReportSubmissionResult(
            success=True,
            external_id=f"QT-RUN-{run_id[:8]}",
            url=config.get("base_url", "https://qtest.example.com")
            + f"/p/{project_key}/portal#tab=testRun&object={run_id[:8]}",
        )
