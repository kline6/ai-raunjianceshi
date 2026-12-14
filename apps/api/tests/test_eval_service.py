"""M4-8 评估框架服务测试（使用打包的基准数据集 M4-8a）。"""

from __future__ import annotations

from pathlib import Path

from divine_api.services.eval_service import run_eval

# apps/api/tests/<this> → 代码库根目录是 parents[3]。
_FIXTURES = Path(__file__).resolve().parents[3] / "eval" / "fixtures"


def test_bundled_fixtures_are_complete() -> None:
    assert len(list((_FIXTURES / "prds").glob("prd-*.md"))) == 20
    assert len(list((_FIXTURES / "openapi").glob("api-*.yaml"))) == 10
    assert len(list((_FIXTURES / "failed_runs").glob("run-*.json"))) == 15


def test_zero_eval_is_green() -> None:
    result = run_eval(_FIXTURES, suite_name="zero-smoke")
    assert result.fixtures_count == 45
    # """零级评估必须完全通过（最终决定标准）：每个确定性评分器都通过。 """
    assert result.failed == 0
    assert result.passed == 45
