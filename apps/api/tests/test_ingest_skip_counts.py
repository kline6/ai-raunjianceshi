"""Check that skipped lifecycle cases stay distinct from failures after ingest."""

from __future__ import annotations

from typing import TYPE_CHECKING
from xml.etree.ElementTree import fromstring

import pytest
from httpx import ASGITransport, AsyncClient

if TYPE_CHECKING:
    from api_harness import ApiDb


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcomes", "passed", "failed", "status"),
    [
        (["PASSED", "PASSED", "FAILED", "SKIPPED"], 2, 1, "FAIL"),
        (["SKIPPED"], 0, 0, "FAIL"),
        (["PASSED", "SKIPPED"], 1, 0, "FAIL"),
        (["ERROR", "SKIPPED"], 0, 1, "FAIL"),
        (["PASSED"], 1, 0, "PASS"),
        ([], 0, 0, "FAIL"),
    ],
)
async def test_ingest_skip_counts_match_run_detail(
    api_db: ApiDb, outcomes: list[str], passed: int, failed: int, status: str
) -> None:
    user = await api_db.seed_user(email="ingest-counts@example.com")
    ws = await api_db.member_workspace(user, slug="ingest-counts")
    async with AsyncClient(
        transport=ASGITransport(app=api_db.app_for(user)),
        base_url="http://test",
        headers={"X-Workspace-Id": ws.id},
    ) as client:
        cases = [{"sourceRef": str(i), "name": f"case_{i}"} for i in range(max(1, len(outcomes)))]
        imported = await client.post(
            "/api/v1/test-cases/bulk-import",
            json={"projectSlug": "counts", "suiteName": "Checks", "cases": cases},
        )
        assert imported.status_code == 200
        payload = {
            "projectId": imported.json()["projectId"],
            "suiteName": "Checks",
            "name": "Counts",
            "results": [
                {"name": f"case_{i}", "outcome": outcome} for i, outcome in enumerate(outcomes)
            ],
        }
        # Replay the same results on finalize: counts must survive a fresh session and retry.
        added = await client.post("/api/v1/runs/ingest", json={**payload, "finalize": False})
        assert added.status_code == 201 and added.json()["status"] == "RUNNING"
        run_id = added.json()["runId"]
        final = await client.post("/api/v1/runs/ingest", json={**payload, "runId": run_id})
        assert final.status_code == 201
        detail = await client.get(f"/api/v1/runs/{run_id}")
        assert detail.status_code == 200

    assert final.json()["status"] == detail.json()["status"] == status
    summary = detail.json()["summary"]
    for response in (added, final):
        result = response.json()
        assert result["total"] == summary["total_steps"] == len(outcomes)
        assert result["passed"] == summary["passed_steps"] == passed
        assert result["failed"] == summary["failed_steps"] == failed


@pytest.mark.asyncio
async def test_ingest_cannot_pass_after_silently_dropping_a_result(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="ingest-unmatched@example.com")
    ws = await api_db.member_workspace(user, slug="ingest-unmatched")
    async with AsyncClient(
        transport=ASGITransport(app=api_db.app_for(user)),
        base_url="http://test",
        headers={"X-Workspace-Id": ws.id},
    ) as client:
        imported = await client.post(
            "/api/v1/test-cases/bulk-import",
            json={
                "projectSlug": "matched",
                "suiteName": "Checks",
                "cases": [
                    {"sourceRef": "a", "name": "known"},
                ],
            },
        )
        assert imported.status_code == 200
        payload = {
            "projectId": imported.json()["projectId"],
            "suiteName": "Checks",
            "name": "One missing case",
        }
        started = await client.post("/api/v1/runs/ingest", json={**payload, "finalize": False})
        assert started.status_code == 201
        run_id = started.json()["runId"]
        good = {"name": "known", "outcome": "PASSED"}
        response = await client.post(
            "/api/v1/runs/ingest",
            json={
                **payload,
                "runId": run_id,
                "results": [good, {"name": "renamed-or-missing", "outcome": "FAILED"}],
            },
        )
        assert response.status_code == 409
        assert "renamed-or-missing" in response.json()["detail"]
        unchanged = await client.get(f"/api/v1/runs/{run_id}")
        assert unchanged.status_code == 200
        assert unchanged.json()["status"] == "RUNNING"
        assert unchanged.json()["summary"]["total_steps"] == 0
        retried = await client.post(
            "/api/v1/runs/ingest", json={**payload, "runId": run_id, "results": [good]}
        )
        assert retried.status_code == 201
        assert (retried.json()["status"], retried.json()["total"]) == ("PASS", 1)


@pytest.mark.asyncio
async def test_ingest_junit_retains_case_time_when_steps_have_no_timing(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="ingest-junit@example.com")
    ws = await api_db.member_workspace(user, slug="ingest-junit")
    async with AsyncClient(
        transport=ASGITransport(app=api_db.app_for(user)),
        base_url="http://test",
        headers={"X-Workspace-Id": ws.id},
    ) as client:
        imported = await client.post(
            "/api/v1/test-cases/bulk-import",
            json={
                "projectSlug": "report",
                "suiteName": "Checks",
                "cases": [
                    {"sourceRef": "a", "name": "recorded"},
                    {"sourceRef": "b", "name": "ordinary"},
                ],
            },
        )
        assert imported.status_code == 200
        result = await client.post(
            "/api/v1/runs/ingest",
            json={
                "projectId": imported.json()["projectId"],
                "suiteName": "Checks",
                "name": "Grain report",
                "results": [
                    {
                        "name": "recorded",
                        "outcome": "PASSED",
                        "durationMs": 530,
                        "steps": [
                            {"order": 1, "description": "read publication"},
                            {"order": 2, "description": "assert 75.06 percent"},
                        ],
                    },
                    {"name": "ordinary", "outcome": "FAILED", "durationMs": 170},
                ],
            },
        )
        assert result.status_code == 201
        run_id = result.json()["runId"]
        detail = await client.get(f"/api/v1/runs/{run_id}")
        report = await client.get(f"/api/v1/runs/{run_id}/report.junit")
        assert detail.status_code == report.status_code == 200
        assert detail.json()["summary"]["duration_ms"] == 700

    root = fromstring(report.content)
    assert root.attrib["time"] == "0.700"
    assert root.attrib["failures"] == "1"
    assert [x.attrib["time"] for x in root.findall(".//testcase")] == ["0.530", "0.170"]
