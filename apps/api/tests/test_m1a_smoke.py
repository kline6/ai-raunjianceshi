"""M1a 完成度冒烟 E2E（计划 §Task 13）。

单个 happy path 测试：证明已认证用户能够通过每一个 M1a 读端点，
端到端浏览灌入了种子数据的 示例零售 工作区。绑定 ``v0.2.0-m1a`` 里程碑标签。

认证流程说明
--------------
计划里给“以 张敏 身份登录”留了两条路：

* **真实的 FastAPI-Users cookie 登录。** ``POST /auth/cookie/login`` 携带种子密码
原则上可用，但需要测试客户端与认证后端共享会话池，签发的 ``divine_session``
cookie 才能在后续请求中回放。Task 7 的做法（其它所有端点测试都在用）绕过
这套管道：直接通过 ``api_db.client(user)`` 覆盖 ``current_active_user``。
``test_seed_e2e`` 用的正是同一处覆盖，也是计划中书面写明的回退方案。

* **依赖覆盖** —— 也就是这里采用的做法。按邮箱从种子数据中取出 张敏，
传入 ``api_db.client(zhangmin)``，其接线方式与生产认证依赖在 cookie 登录成功后
的做法完全一致。成员 / 作用域 / 能力等全部代码路径仍然端到端执行。

随后是二十条顺序断言，每条都为下一条铺路：能力层级、工作区列表、项目列表、
测试集、用例 + 步骤、执行 + 步骤、缺陷 + 时间线、需求 + 矩阵、集成、文档，
以及三个分析端点。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest
from sqlalchemy import select
from divine_db.models.user import User
from divine_db.models.workspace import Workspace
from divine_db.seed import PROJECT_SLUG, WORKSPACE_SLUG, Seeder

if TYPE_CHECKING:
    from api_harness import ApiDb

# 由播种者实际撰写的邮件（任务9）。计划规格说明为``2213858962@qq.com``
# 但实现的播种使用了示例本地域名。
_MAYA_EMAIL = "zhangmin@example-retail.local"


@pytest.mark.asyncio
async def test_m1a_dod_smoke_e2e(api_db: ApiDb) -> None:
    """以 张敏 身份对灌好种子数据的工作区，逐个驱动 M1a 的每个 GET 端点。"""
    # --- 引导：向测试容器数据库灌入种子数据 + 查询 张敏 + 工作区 ---
    async with api_db.maker() as session:
        await Seeder(session).run_all()
        await session.commit()

    async with api_db.maker() as session:
        email_col = User.__table__.c.email
        zhangmin = await session.scalar(select(User).where(email_col == _MAYA_EMAIL))
        assert zhangmin is not None, "seed must produce 张敏"
        ws_row = await session.scalar(select(Workspace).where(Workspace.slug == WORKSPACE_SLUG))
        assert ws_row is not None, "seed must produce the 示例零售 workspace"
        # 断开：覆盖会打开自己的会话，并重新附加上已关闭的行。
        maya_user = zhangmin
        seeded_ws_id = ws_row.id

    async with api_db.client(maya_user, llm_ready=False) as c:
        # --- (1) GET /capabilities — 手动TCM在LLM设置之前工作 --------
        resp = await c.get("/capabilities")
        assert resp.status_code == 200, resp.text
        caps = resp.json()
        assert "tier" not in caps
        assert caps["llm"]["status"] == "not_configured"
        assert caps["features"]["manual_tcm"] is True
        assert caps["autonomy"]["default"] == "manual"

        # --- (2) GET /auth/me —— 邮箱匹配 张敏，在 Example 工作区中具有 OWNER 成员身份
        resp = await c.get("/api/v1/auth/me")
        assert resp.status_code == 200, resp.text
        me = resp.json()
        assert me["email"] == _MAYA_EMAIL
        example = next(
            (m for m in me["memberships"] if m["workspace"]["slug"] == WORKSPACE_SLUG),
            None,
        )
        assert example is not None, "张敏 must be a member of 示例零售"
        assert example["role"] == "OWNER"

        # --- (3) GET /workspaces — 恰好1个，slug example-retail。捕获id。 ---
        resp = await c.get("/api/v1/workspaces")
        assert resp.status_code == 200, resp.text
        workspaces = resp.json()
        assert isinstance(workspaces, list)
        assert len(workspaces) == 1
        assert workspaces[0]["slug"] == WORKSPACE_SLUG
        workspace_id = cast("str", workspaces[0]["id"])
        assert workspace_id == seeded_ws_id

        # --- (4) X-Workspace-Id header 用于后续跟踪的整个过程 --------
        headers = {"X-Workspace-Id": workspace_id}

        # --- (5) GET /projects — 恰好1个（电子商务Web）。捕获project.id。
        resp = await c.get("/api/v1/projects", headers=headers)
        assert resp.status_code == 200, resp.text
        projects_page = resp.json()
        assert len(projects_page["items"]) == 1
        assert projects_page["items"][0]["slug"] == PROJECT_SLUG
        project_id = cast("str", projects_page["items"][0]["id"])

        # --- (6) GET /suites?projectId=... → 4 个测试集 -----------------------
        resp = await c.get(f"/api/v1/suites?projectId={project_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        suites = resp.json()
        assert isinstance(suites, list)
        assert len(suites) == 4
        first_suite_id = cast("str", suites[0]["id"])

        # --- (7) GET /test-cases?suiteId=... → 至少1个用例。捕获case.id。 ---
        resp = await c.get(f"/api/v1/test-cases?suiteId={first_suite_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        cases_page = resp.json()
        assert len(cases_page["items"]) >= 1
        case_id = cast("str", cases_page["items"][0]["id"])

        # --- (8) GET /test-cases/<case_id> → 包含至少1个步骤 --------------
        resp = await c.get(f"/api/v1/test-cases/{case_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        case_detail = resp.json()
        assert len(case_detail["steps"]) >= 1

        # --- (9) GET /runs?projectId=... → 5 个执行 --------------------------
        resp = await c.get(f"/api/v1/runs?projectId={project_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        runs_page = resp.json()
        assert len(runs_page["items"]) == 5
        first_run_id = cast("str", runs_page["items"][0]["id"])

        # --- (10) GET /runs/<id> → 概要字段存在 ------------------------------
        resp = await c.get(f"/api/v1/runs/{first_run_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        run_detail = resp.json()
        summary = run_detail["summary"]
        for key in ("total_steps", "passed_steps", "failed_steps"):
            assert key in summary, f"run summary missing {key}"

        # --- (11) GET /runs/<id>/steps → 至少1个RunStep ------------------------
        resp = await c.get(f"/api/v1/runs/{first_run_id}/steps", headers=headers)
        assert resp.status_code == 200, resp.text
        run_steps = resp.json()
        assert isinstance(run_steps, list)
        assert len(run_steps) >= 1

        # --- (12) GET /defects → 3 个缺陷 ---------------------------------
        resp = await c.get("/api/v1/defects", headers=headers)
        assert resp.status_code == 200, resp.text
        defects_page = resp.json()
        assert len(defects_page["items"]) == 3
        first_defect_id = cast("str", defects_page["items"][0]["id"])

        # --- (13) GET /defects/<id>/timeline → 至少1条记录 --------------------
        resp = await c.get(f"/api/v1/defects/{first_defect_id}/timeline", headers=headers)
        assert resp.status_code == 200, resp.text
        timeline = resp.json()
        assert isinstance(timeline, list)
        assert len(timeline) >= 1

        # --- (14) GET /requirements?projectId=... → 6 个 ----------------------
        resp = await c.get(f"/api/v1/requirements?projectId={project_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        requirements_page = resp.json()
        assert len(requirements_page["items"]) == 6

        # --- (15) GET /traceability/matrix?projectId=... → 3 个顶级键 -
        resp = await c.get(f"/api/v1/traceability/matrix?projectId={project_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        matrix = resp.json()
        assert set(matrix.keys()) == {"requirements", "cases", "defects"}

        # --- (16) GET /integrations → 9 个 ------------------------------------
        resp = await c.get("/api/v1/integrations", headers=headers)
        assert resp.status_code == 200, resp.text
        integrations = resp.json()
        assert isinstance(integrations, list)
        assert len(integrations) == 9

        # --- (17) GET /documents → 0 个（种子数据没有文档） ---------------
        resp = await c.get("/api/v1/documents", headers=headers)
        assert resp.status_code == 200, resp.text
        documents_page = resp.json()
        assert len(documents_page["items"]) == 0

        # --- (18) GET /analytics/kpis → 数字passRate -------------------
        resp = await c.get(
            f"/api/v1/analytics/kpis?projectId={project_id}&period=7d",
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        kpis = resp.json()
        assert isinstance(kpis["passRate"], int | float)

        # --- (19) GET /analytics/flaky → 列表（可能为空） ---------------
        resp = await c.get(f"/api/v1/analytics/flaky?projectId={project_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        flaky = resp.json()
        assert isinstance(flaky, list)

        # --- (20) GET /analytics/readiness → 0..100 分数 -----------------
        resp = await c.get(f"/api/v1/analytics/readiness?projectId={project_id}", headers=headers)
        assert resp.status_code == 200, resp.text
        readiness = resp.json()
        score = readiness["score"]
        assert isinstance(score, int)
        assert 0 <= score <= 100
