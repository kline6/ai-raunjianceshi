"""The raw report must not count unexecuted checks as verified requirements."""

from __future__ import annotations

from pathlib import Path

from divine_lifecycle.models import Mode, RunSummary
from divine_lifecycle.models import TestOutcome as Outcome
from divine_lifecycle.models import TestResult as Result
from divine_lifecycle.paths import build_paths
from divine_lifecycle.report import write_raw_report


def _risks(tmp_path: Path, *results: Result) -> str:
    paths = build_paths(tmp_path, Mode.BACKEND)
    paths.ensure()
    summary = RunSummary(
        project="checks",
        mode=Mode.BACKEND,
        base_url="http://test",
        total=len(results),
        passed=sum(r.status == Outcome.PASSED for r in results),
        failed=sum(r.status == Outcome.FAILED for r in results),
        skipped=sum(r.status == Outcome.SKIPPED for r in results),
        errored=sum(r.status == Outcome.ERROR for r in results),
        duration_ms=0,
        results=list(results),
        ready=True,
    )
    write_raw_report(summary, paths, "2026-12-12")
    return paths.raw_report_md.read_text(encoding="utf-8").split("Key Gaps / Risks")[-1]


def test_skipped_is_an_unverified_requirement(tmp_path: Path) -> None:
    skipped = Result("TC01", "review", "", Outcome.SKIPPED, 0, error="no automation file exported")
    risks = _risks(tmp_path, skipped)
    assert "TC01 review" in risks and "skipped" in risks.lower()
    assert "no automation file exported" in risks
    assert "all generated requirements passed" not in risks


def test_skipped_and_failed_both_appear_in_risks(tmp_path: Path) -> None:
    failed = Result("TC01", "share", "", Outcome.FAILED, 0, error="trace\n75.06% < 76.00%")
    skipped = Result("TC02", "review", "", Outcome.SKIPPED, 0)
    risks = _risks(tmp_path, failed, skipped)
    assert "TC01 share: 75.06% < 76.00%" in risks
    assert "TC02 review" in risks and "skipped" in risks.lower()


def test_empty_run_cannot_claim_all_passed(tmp_path: Path) -> None:
    risks = _risks(tmp_path)
    assert "all generated requirements passed" not in risks
    assert "no tests" in risks.lower()


def test_all_passed_has_no_gaps(tmp_path: Path) -> None:
    passed = Result("TC01", "share", "", Outcome.PASSED, 0)
    assert "No gaps detected" in _risks(tmp_path, passed)
