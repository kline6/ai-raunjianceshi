"""对已提交的 Brewly 演示测试集 fixture 做形状校验。

该 fixture 是为 ZERO 层级演示回放（`make demo`）而提交的
真实 AI 生成输出。每个步骤都必须能在 ZERO 层级执行，
也就意味着要显式的 ``code`` 包络，并路由到工作区已注册的
MCP 服务商。播种器在 DB 层的幂等性由 demo compose 冒烟覆盖，
不在此处。

"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from divine_shared.domain.enums import CaseSource, CaseStatus, Priority, TargetKind

FIXTURE = Path(__file__).parents[3] / "examples" / "demo-app" / "suite.json"

# 来自 divine_mcp.providers.builtin_specs 的内置服务商名 —— demo
# 播种不注册自定义行，所以步骤必须路由到 bundled 内置项。
PROVIDER_FOR_TARGET = {"BE_REST": "api-http-mcp", "FE_WEB": "playwright-mcp"}


@pytest.fixture(scope="module")
def suite() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data


def test_fixture_has_suite_and_cases(suite: dict[str, Any]) -> None:
    assert suite["suite"].startswith("Brewly")
    assert len(suite["cases"]) >= 4


def test_every_case_is_valid(suite: dict[str, Any]) -> None:
    for case in suite["cases"]:
        assert CaseSource(case["source"]) is CaseSource.AI
        assert CaseStatus(case["status"]) is CaseStatus.ACTIVE
        Priority(case["priority"])
        assert TargetKind(case["target_kind"]).value in PROVIDER_FOR_TARGET
        assert case["mcp_provider"] == PROVIDER_FOR_TARGET[case["target_kind"]]
        assert case["steps"], f"case {case['name']!r} has no steps"


def test_every_step_is_zero_tier_executable(suite: dict[str, Any]) -> None:
    for case in suite["cases"]:
        orders = [s["order"] for s in case["steps"]]
        assert orders == list(range(len(orders))), f"non-sequential orders in {case['name']!r}"
        for step in case["steps"]:
            assert step["action"] and step["expected"]
            code = step["code"]
            assert isinstance(code, dict) and code.get("tool"), (
                f"step {step['order']} of {case['name']!r} lacks a code envelope"
            )
            for assertion in code.get("assertions", []):
                assert assertion.get("tool"), f"assertion without tool in {case['name']!r}"


def test_urls_use_demo_app_placeholder(suite: dict[str, Any]) -> None:
    for case in suite["cases"]:
        for step in case["steps"]:
            url = step["code"].get("arguments", {}).get("url")
            if url is not None:
                assert url.startswith("${DEMO_APP_URL}"), f"hardcoded URL in {case['name']!r}"
