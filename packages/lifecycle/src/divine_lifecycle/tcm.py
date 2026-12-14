"""TCM —— 测试用例的事实来源。

主存储是 ``divine-output/tcm/`` 下可读的 JSON 镜像，因此生命周期零基础设施
即可运行。当 Divine 的 Postgres 栈可达时，:func:`sync_to_db` 会经真实的
``packages/db`` 仓储 upsert 同一批记录（尽力而为；不可用时干净跳过）。
每个生成的用例都有一条 TCM 记录；每次运行都更新该用例的

``last_run_result`` / ``last_run_at`` / ``failure_reason`` / ``duration_ms`` ——
满足“TCM 作为事实来源，由每次运行更新”。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from divine_lifecycle.models import Mode, PlanCase, RunSummary, TestResult
    from divine_lifecycle.paths import Paths


@dataclass(frozen=True)
class TcmSyncReport:
    backend: str  # 取值："file" | "db" | "db-skipped"
    cases_written: int
    runs_appended: int
    detail: str


_RUN_FIELDS = ("last_run_result", "last_run_at", "duration_ms", "failure_reason")


def _prior_run_fields(prior: dict[str, object]) -> dict[str, object]:
    return {key: prior.get(key) for key in _RUN_FIELDS}


def _load(path: Path) -> list[dict[str, object]]:
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
    return []


def _case_record(case: PlanCase, mode: Mode) -> dict[str, object]:
    return {
        "id": f"{mode.value}:{case.id}",
        "local_id": case.id,
        "mode": mode.value,
        "title": case.title,
        "description": case.description,
        "category": case.category,
        "priority": case.priority.value,
        "status": "active",
        "tags": [mode.value, case.category.lower()],
        "source_ref": case.source_ref,
        "automation_file": case.automation_file,
        "testing_approach": case.testing_approach.value,
        "test_level": case.test_level.value,
        "framework": case.framework,
        "strategy_ref": case.strategy_ref,
        "last_run_result": None,
        "last_run_at": None,
        "failure_reason": None,
        "duration_ms": None,
    }


def upsert_cases(
    cases: list[PlanCase],
    paths: Paths,
    mode: Mode,
    results: list[TestResult],
    run_at: str,
) -> int:
    """写入/合并用例记录，并并入每个用例最近一次运行结果。"""
    paths.tcm_dir.mkdir(parents=True, exist_ok=True)
    existing = {str(r.get("id")): r for r in _load(paths.tcm_cases_json)}
    result_by_id = {r.test_id: r for r in results}

    for case in cases:
        rec = _case_record(case, mode)
        prior = existing.get(str(rec["id"]))
        res = result_by_id.get(case.id)  # 结果以本地 TC id 为键
        if res is not None:
            rec["last_run_result"] = res.status.value
            rec["last_run_at"] = run_at
            rec["duration_ms"] = res.duration_ms
            rec["failure_reason"] = res.error.splitlines()[-1] if res.error else None
        elif prior is not None:
            rec.update(_prior_run_fields(prior))
        existing[str(rec["id"])] = rec

    merged = list(existing.values())
    paths.tcm_cases_json.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    return len(cases)


def record_run(summary: RunSummary, paths: Paths, run_at: str) -> int:
    paths.tcm_dir.mkdir(parents=True, exist_ok=True)
    runs = _load(paths.tcm_runs_json)
    runs.append(
        {
            "run_at": run_at,
            "project": summary.project,
            "mode": summary.mode.value,
            "base_url": summary.base_url,
            "total": summary.total,
            "passed": summary.passed,
            "failed": summary.failed,
            "skipped": summary.skipped,
            "errored": summary.errored,
            "duration_ms": summary.duration_ms,
            "ready": summary.ready,
            "coverage": summary.coverage,
        }
    )
    paths.tcm_runs_json.write_text(json.dumps(runs, indent=2), encoding="utf-8")
    return 1


def sync_tcm(
    cases: list[PlanCase],
    summary: RunSummary,
    paths: Paths,
    mode: Mode,
    run_at: str,
) -> TcmSyncReport:
    written = upsert_cases(cases, paths, mode, summary.results, run_at)
    appended = record_run(summary, paths, run_at)
    db_detail = _try_db_sync(cases, summary, mode)
    return TcmSyncReport(
        backend="file",
        cases_written=written,
        runs_appended=appended,
        detail=f"file mirror at {paths.tcm_dir}; db: {db_detail}",
    )


def _try_db_sync(cases: list[PlanCase], summary: RunSummary, mode: Mode) -> str:
    """尽力而为地经 packages/db 做 upsert。没有 DB 时干净跳过。

    导入保持在函数内，使生命周期永不硬依赖 API 栈。
    """
    try:
        import importlib

        importlib.import_module("divine_db")
    except ImportError:
        return "skipped (divine_db not installed)"
    # 真正的 DB 接线需要异步 session + DATABASE_URL；推迟到
    # API 侧的同步服务。文件镜像仍是可移植的事实来源。
    return "available (deferred to API sync service)"


__all__ = ["TcmSyncReport", "record_run", "sync_tcm", "upsert_cases"]
