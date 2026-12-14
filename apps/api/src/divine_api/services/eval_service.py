"""评估夹具（M4-8）——用黄金夹具给生成器/诊断质量打分。

把 ``eval/fixtures`` 下随包的三个夹具测试集（M4-8a）跑过
确定性评分器，使该夹具即使没有 LLM 也是绿的（DoD：在任何
LLM 增强之前，评估必须在 ZERO 下通过）：

* ``prds``——可推导的用户故事用例数 ≥ ``min_cases``。
* ``openapi``——解析规格，操作数 ≥ ``min_operations``。
* ``failed_runs``——基于规则的 :class:`DefectCategorizer` 分桶必须等于
  黄金 ``expected_category``。

每个测试集都有一个 ``index.json`` 承载黄金预期。该夹具是
纯函数且同步的（夹具很小）；路由持久化一行 ``EvalRun``。
LLM 评分评估（用真实服务商做语义打分）在 v1.x 里叠加在其上。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from divine_api.services.defect_auto_filer import DefectCategorizer

SUITES = ("prds", "openapi", "failed_runs")


@dataclass(frozen=True)
class FixtureResult:
    """单个夹具的通过/失败 + 报告中一句简短理由。"""

    suite: str
    fixture: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class EvalResult:
    """所有已跑测试集的评估结果汇总。"""

    suite_name: str
    fixtures_count: int
    passed: int
    failed: int
    results: list[FixtureResult]


@dataclass(frozen=True)
class SuiteInfo:
    """一个黄金数据集测试集 + 其夹具数量（M5-2 仪表盘）。"""

    suite: str
    fixtures: int


def list_suites(fixtures_dir: Path) -> list[SuiteInfo]:
    """枚举随包的黄金数据集及其夹具数量。

        统计每个测试集 ``index.json`` 的条目数，使评估界面无需重读
        每个夹具文件就能展示每周 CI 打的分数基于什么。
    """
    out: list[SuiteInfo] = []
    for suite in SUITES:
        out.append(SuiteInfo(suite=suite, fixtures=len(_load_index(fixtures_dir / suite))))
    return out


def run_eval(fixtures_dir: Path, *, suite_name: str = "default") -> EvalResult:
    """对 ``fixtures_dir`` 下每个夹具打分并汇总通过/失败。"""
    results: list[FixtureResult] = []
    results.extend(_score_prds(fixtures_dir / "prds"))
    results.extend(_score_openapi(fixtures_dir / "openapi"))
    results.extend(_score_failed_runs(fixtures_dir / "failed_runs"))
    passed = sum(1 for r in results if r.passed)
    return EvalResult(
        suite_name=suite_name,
        fixtures_count=len(results),
        passed=passed,
        failed=len(results) - passed,
        results=results,
    )


def _as_int(value: object, default: int) -> int:
    return value if isinstance(value, int) else default


def _load_index(suite_dir: Path) -> dict[str, dict[str, object]]:
    index = suite_dir / "index.json"
    if not index.is_file():
        return {}
    parsed = json.loads(index.read_text())
    return parsed if isinstance(parsed, dict) else {}


def _score_prds(suite_dir: Path) -> list[FixtureResult]:
    out: list[FixtureResult] = []
    for name, meta in _load_index(suite_dir).items():
        text = (suite_dir / name).read_text()
        stories = sum(1 for line in text.splitlines() if line.strip().lower().startswith("- as a"))
        min_cases = _as_int(meta.get("min_cases", 1), 1)
        ok = stories >= min_cases
        out.append(FixtureResult("prds", name, ok, f"{stories} stories (min {min_cases})"))
    return out


def _score_openapi(suite_dir: Path) -> list[FixtureResult]:
    out: list[FixtureResult] = []
    methods = {"get", "post", "put", "patch", "delete", "head", "options"}
    for name, meta in _load_index(suite_dir).items():
        spec = json.loads((suite_dir / name).read_text())
        paths = spec.get("paths", {}) if isinstance(spec, dict) else {}
        ops = sum(
            1
            for item in paths.values()
            if isinstance(item, dict)
            for verb in item
            if verb.lower() in methods
        )
        min_ops = _as_int(meta.get("min_operations", 1), 1)
        ok = ops >= min_ops
        out.append(FixtureResult("openapi", name, ok, f"{ops} operations (min {min_ops})"))
    return out


def _score_failed_runs(suite_dir: Path) -> list[FixtureResult]:
    categorizer = DefectCategorizer()
    out: list[FixtureResult] = []
    for name, meta in _load_index(suite_dir).items():
        record = json.loads((suite_dir / name).read_text())
        log = str(record.get("step_log", ""))
        expected = str(meta.get("expected_category", "")) if isinstance(meta, dict) else ""
        kind = categorizer.categorize(stderr=log, stdout="", assertion_message=None)
        ok = kind.value == expected
        out.append(FixtureResult("failed_runs", name, ok, f"got {kind.value}, expected {expected}"))
    return out
