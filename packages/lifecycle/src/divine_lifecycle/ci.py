"""divine ci —— 在 CI 中跑测试、发布 PR 评论、给出用于合并门禁的退出码。

调用方式：``python -m divine_lifecycle.ci [--config ...] [--dry-run]``
或通过 ``npx @kline/divine-mcp ci``。

退出码（合并门禁）：0 = 全部通过 · 1 = 有用例失败 · 2 = 基础设施错误。
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING, TypedDict

from divine_lifecycle.ci_report import render_pr_comment
from divine_lifecycle.publishers import make_publisher

if TYPE_CHECKING:
    from collections.abc import Mapping

_PASS_STATES = ("PASSED", "PASS")


class SummaryView(TypedDict):
    total_steps: int
    passed_steps: int
    failed_steps: int
    duration_ms: int | None


def _as_int(value: object) -> int:
    try:
        return int(value) if isinstance(value, (str, bytes, int, float)) else 0
    except ValueError:
        return 0


def exit_code_for(*, failed: int, infra_error: bool) -> int:
    if infra_error:
        return 2
    return 1 if failed else 0


def build_comment_from_run(
    summary: Mapping[str, object], cases: list[dict[str, object]], *, dashboard_url: str
) -> str:
    duration = summary.get("duration_ms")
    return render_pr_comment(
        cases=cases,
        passed=_as_int(summary.get("passed_steps")),
        failed=_as_int(summary.get("failed_steps")),
        duration_ms=duration if isinstance(duration, int) else None,
        dashboard_url=dashboard_url,
    )


def _summary_view(data: dict[str, object]) -> SummaryView:
    """把 run_tests 信封里的 ``data`` 归一化成渲染器契约要求的扁平结构
    （passed_steps/failed_steps/duration_ms）。

    与计划稿的偏差：实际的 ``run_tests`` 信封把运行结果以 ``summary_to_json``
    （``totals``/``durationMs``）直接放在 ``data`` 上，而不是计划稿假设的
    带 ``*_steps`` 键的 ``data["run"]``。
    """
    raw_totals = data.get("totals")
    totals = raw_totals if isinstance(raw_totals, dict) else {}
    raw_duration = data.get("durationMs")
    return {
        "total_steps": _as_int(totals.get("total")),
        "passed_steps": _as_int(totals.get("passed")),
        "failed_steps": _as_int(totals.get("failed")) + _as_int(totals.get("errored")),
        "duration_ms": raw_duration if isinstance(raw_duration, int) else None,
    }


def _collect_cases(data: dict[str, object], config_path: str) -> list[dict[str, object]]:
    """按上次运行结果生成每用例一行（通过和失败都包括），失败用例再附上
    失败摘要（计划 #4）。

    每用例列表来自运行信封的 ``results``（每个测试的权威通过/失败结论）；
    失败摘要来自按标题索引的 ``load_failed_cases``。在纯 CI 模式（没有服务器
    URL）下，证据链接降级为空。
    """
    excerpts = _failure_excerpts(config_path)
    cases: list[dict[str, object]] = []
    results = data.get("results")
    for r in results if isinstance(results, list) else []:
        if not isinstance(r, dict):
            continue
        title = str(r.get("title") or r.get("testId") or "untitled")
        status = "PASS" if str(r.get("status", "")).upper() in _PASS_STATES else "FAIL"
        row: dict[str, object] = {"title": title, "status": status, "evidence_url": ""}
        if status == "FAIL" and title in excerpts:
            row["failure_excerpt"] = excerpts[title]
        cases.append(row)
    return cases


def _failure_excerpts(config_path: str) -> dict[str, str]:
    """按 title 索引的、有字节预算的失败 markdown，来自上次运行的输出目录。"""
    try:
        from divine_lifecycle.config import load_config
        from divine_lifecycle.failure_context import build_failure_markdown, load_failed_cases

        cfg = load_config(config_path)
        return {
            c.title: build_failure_markdown([c], budget_bytes=1500)
            for c in load_failed_cases(cfg.output_dir)
        }
    except Exception:
        return {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="divine-ci")
    parser.add_argument("--config", default="divine.config.json")
    parser.add_argument(
        "--dry-run", action="store_true", help="print markdown, jangan publish (debug lokal)"
    )
    args = parser.parse_args(argv)

    # 1. RUN —— 与 MCP 工具 run_tests 相同的路径
    from divine_lifecycle.tools import run_tests

    envelope = run_tests(args.config)
    if not isinstance(envelope, dict):
        return 2
    raw_data = envelope.get("data")
    data = raw_data if isinstance(raw_data, dict) else {}
    # 基础设施错误 = 测试跑起来之前就失败（没有产生 totals/results）
    infra_error = not envelope.get("success") and not data.get("totals")

    view = _summary_view(data)
    cases = _collect_cases(data, args.config)

    # 2. 渲染 + 发布
    md = build_comment_from_run(view, cases, dashboard_url=str(data.get("dashboard_url", "")))
    if args.dry_run:
        print(md)
    else:
        publisher = make_publisher()
        if publisher is not None:
            publisher.publish(md)
        else:
            print(md)  # 未知 forge / 无 token：只打印，不要失败

    return exit_code_for(failed=view["failed_steps"], infra_error=infra_error)


if __name__ == "__main__":
    sys.exit(main())
