"""批量测试案例数据替换和变量绑定的测试。"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_shared.domain.enums import CaseSource, Role, TargetKind

if TYPE_CHECKING:
    from api_harness import ApiDb


async def _seed_case_with_steps(
    api_db: ApiDb,
    suite_id: str,
    *,
    public_id: str,
    steps_data: list[tuple[str, str, dict[str, object]]],
    dataset_rows: list[dict[str, object]] | None = None,
) -> TestCase:
    case = TestCase(
        suite_id=suite_id,
        public_id=public_id,
        name=f"Case {public_id}",
        source=CaseSource.MANUAL,
        dataset_rows=dataset_rows,
    )
    await api_db.add_all([case])
    steps: list[TestStep] = []
    for idx, (action, code_str, data_dict) in enumerate(steps_data, start=1):
        step = TestStep(
            case_id=case.id,
            order=idx,
            action=action,
            expected="Element responds",
            code=code_str,
            data=data_dict,
            mcp_provider="playwright-mcp",
            target_kind=TargetKind.FE_WEB,
        )
        steps.append(step)
    await api_db.add_all(steps)
    return case


@pytest.mark.asyncio
async def test_bulk_batch_replace_data(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="replace-data@example.com")
    ws = await api_db.member_workspace(user, slug="replace-data-ws", role=Role.QA)
    proj = Project(workspace_id=ws.id, slug="p-data", name="Data Proj")
    await api_db.add_all([proj])
    suite = Suite(project_id=proj.id, name="Data Suite", order=0)
    await api_db.add_all([suite])

    case1 = await _seed_case_with_steps(
        api_db,
        suite.id,
        public_id="TC-REP-1",
        steps_data=[
            (
                "Navigate to https://old-app.test",
                json.dumps(
                    {"tool": "browser_navigate", "arguments": {"url": "https://old-app.test"}}
                ),
                {"url": "https://old-app.test"},
            ),
            (
                "Type into input#user",
                json.dumps({"tool": "browser_type", "arguments": {"text": "alice@old.com"}}),
                {"raw_value": "alice@old.com"},
            ),
        ],
    )
    case2 = await _seed_case_with_steps(
        api_db,
        suite.id,
        public_id="TC-REP-2",
        steps_data=[
            (
                "Type into input#email",
                json.dumps({"tool": "browser_type", "arguments": {"text": "bob@old.com"}}),
                {"raw_value": "bob@old.com"},
            ),
        ],
        dataset_rows=[{"values": {"login": "alice@old.com"}}],
    )

    async with api_db.client(user) as c:
        resp = await c.post(
            "/api/v1/test-cases/bulk-update",
            json={
                "ids": [case1.id, case2.id],
                "action": "batch_replace_data",
                "payload": {
                    "findText": "old.com",
                    "replaceWith": "new.com",
                    "targetField": "all",
                },
            },
            headers={"X-Workspace-Id": ws.id},
        )
        assert resp.status_code == 200, resp.text
        res_data = resp.json()
        assert res_data["updated"] == 2

        # 验证案例 1 更新
        detail1 = (
            await c.get(f"/api/v1/test-cases/{case1.id}", headers={"X-Workspace-Id": ws.id})
        ).json()
        assert (
            "https://new.com" in detail1["steps"][0]["action"]
            or "old.com" not in detail1["steps"][1]["action"]
        )
        assert "alice@new.com" in detail1["steps"][1]["code"]

        # 验证案例 2 更新，包括 dataset_rows
        detail2 = (
            await c.get(f"/api/v1/test-cases/{case2.id}", headers={"X-Workspace-Id": ws.id})
        ).json()
        assert "bob@new.com" in detail2["steps"][0]["code"]
        assert detail2["datasetRows"][0]["values"]["login"] == "alice@new.com"


@pytest.mark.asyncio
async def test_bulk_replace_json_strings_preserves_types_keys_and_scope(api_db: ApiDb) -> None:
    """批量替换只改匹配到的字符串值。列名、行标识和数字类型不能被改写。"""
    user = await api_db.seed_user(email="replace-grain@example.com")
    ws = await api_db.member_workspace(user, slug="replace-grain-ws")
    project = Project(workspace_id=ws.id, slug="grain", name="粮食")
    await api_db.add_all([project])
    suite = Suite(project_id=project.id, name="表1", order=0)
    await api_db.add_all([suite])
    code = json.dumps({"tool": "check", "arguments": {"text": "夏粮"}})
    case = await _seed_case_with_steps(
        api_db,
        suite.id,
        public_id="TC-GRAIN",
        steps_data=[
            ("核验夏粮", code, {"夏粮": ["夏粮", {"万吨": 14974.6}, False, None]}),
        ],
        dataset_rows=[
            {"id": "夏粮", "enabled": True, "values": {"品种": "夏粮", "万吨": "14974.6"}},
        ],
    )
    headers = {"X-Workspace-Id": ws.id}
    async with api_db.client(user, llm_ready=False) as client:

        async def replace(old: str, new: str, target: str, count: int) -> None:
            response = await client.post(
                "/api/v1/test-cases/bulk-update",
                headers=headers,
                json={
                    "ids": [case.id],
                    "action": "batch_replace_data",
                    "payload": {"findText": old, "replaceWith": new, "targetField": target},
                },
            )
            assert response.status_code == 200, response.text
            assert response.json()["updated"] == count
            assert len(response.json()["auditIds"]) == count

        await replace("夏粮", "核定产量", "text", 1)
        url = f"/api/v1/test-cases/{case.id}"
        text_only = (await client.get(url, headers=headers)).json()
        assert text_only["steps"][0]["action"] == "核验核定产量"
        assert text_only["steps"][0]["data"]["夏粮"][0] == "夏粮"
        assert text_only["datasetRows"][0]["values"]["品种"] == "夏粮"

        label = '全国"修正值"\\2025'
        await replace("夏粮", label, "all", 1)
        await replace("夏粮", label, "all", 0)
        await replace("14974.6", "14974.6", "all", 0)
        await replace("14974.6", "14973.8", "text", 0)
        await replace("14974.6", "14973.8", "all", 1)
        saved = (await client.get(url, headers=headers)).json()
        step = saved["steps"][0]
        assert json.loads(step["code"])["arguments"]["text"] == label
        assert step["data"] == {"夏粮": [label, {"万吨": 14974.6}, False, None]}
        assert saved["datasetRows"] == [
            {"id": "夏粮", "enabled": True, "values": {"品种": label, "万吨": "14973.8"}}
        ]


@pytest.mark.asyncio
async def test_bulk_batch_bind_variable(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="bind-var@example.com")
    ws = await api_db.member_workspace(user, slug="bind-var-ws", role=Role.QA)
    proj = Project(workspace_id=ws.id, slug="p-bind", name="Bind Proj")
    await api_db.add_all([proj])
    suite = Suite(project_id=proj.id, name="Bind Suite", order=0)
    await api_db.add_all([suite])

    case1 = await _seed_case_with_steps(
        api_db,
        suite.id,
        public_id="TC-BND-1",
        steps_data=[
            (
                "Type into input[name='password']",
                json.dumps(
                    {
                        "tool": "browser_type",
                        "arguments": {"target": "input[name='password']", "text": "Secret1"},
                    }
                ),
                {"selector": "input[name='password']", "masked": True},
            ),
        ],
    )
    case2 = await _seed_case_with_steps(
        api_db,
        suite.id,
        public_id="TC-BND-2",
        steps_data=[
            (
                "Type into input#pwd",
                json.dumps(
                    {
                        "tool": "browser_type",
                        "arguments": {"target": "input#pwd", "text": "Secret2"},
                    }
                ),
                {"selector": "input#pwd", "masked": True},
            ),
        ],
    )

    async with api_db.client(user) as c:
        resp = await c.post(
            "/api/v1/test-cases/bulk-update",
            json={
                "ids": [case1.id, case2.id],
                "action": "batch_bind_variable",
                "payload": {
                    "targetField": "password",
                    "variableKey": "admin_pwd",
                },
            },
            headers={"X-Workspace-Id": ws.id},
        )
        assert resp.status_code == 200, resp.text
        res_data = resp.json()
        assert res_data["updated"] == 2

        # 检查两个案例现在都有 {{admin_pwd}}
        detail1 = (
            await c.get(f"/api/v1/test-cases/{case1.id}", headers={"X-Workspace-Id": ws.id})
        ).json()
        code1 = json.loads(detail1["steps"][0]["code"])
        assert code1["arguments"]["text"] == "{{admin_pwd}}"

        detail2 = (
            await c.get(f"/api/v1/test-cases/{case2.id}", headers={"X-Workspace-Id": ws.id})
        ).json()
        code2 = json.loads(detail2["steps"][0]["code"])
        assert code2["arguments"]["text"] == "{{admin_pwd}}"
