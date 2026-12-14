"""端到端种子冒烟测试（Task 9 §9.6）。

在全新的测试容器数据库上跑 示例零售 种子脚本，然后沿用既有的 ``api_db``
覆盖模式冒充 张敏 驱动读 API。断言列出每个灌好种子的测试集后，总数恰好是
18 个用例 —— 即种子脚本端到端产出了 M0-7 的验收形态。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select
from divine_db.models.project import Project, Suite
from divine_db.models.user import User
from divine_db.models.workspace import Workspace
from divine_db.seed import PROJECT_SLUG, WORKSPACE_SLUG, Seeder

if TYPE_CHECKING:
    from api_harness import ApiDb


@pytest.mark.asyncio
async def test_seed_lists_eighteen_cases_via_api(api_db: ApiDb) -> None:
    """种子脚本 → 以 张敏 身份经 /test-cases 列出每个测试集 → 用例总数 == 18。"""
    # 从当前会话分离，以防止覆盖（它会打开自己的会话）重新附着关闭的实例。
    async with api_db.maker() as session:
        await Seeder(session).run_all()
        await session.commit()

    # 查询 张敏 + 灌了种子的工作区 + 项目 + 测试集，供 API 调用使用。
    async with api_db.maker() as session:
        ws = await session.scalar(select(Workspace).where(Workspace.slug == WORKSPACE_SLUG))
        assert ws is not None
        project = await session.scalar(
            select(Project).where(Project.workspace_id == ws.id, Project.slug == PROJECT_SLUG)
        )
        assert project is not None
        suite_rows = list(
            (await session.scalars(select(Suite).where(Suite.project_id == project.id))).all()
        )
        email_col = User.__table__.c.email
        zhangmin = await session.scalar(select(User).where(email_col == "zhangmin@example-retail.local"))
        assert zhangmin is not None
        # 断开与当前会话的连接，以便应用覆盖（它会打开自己的会话）
        # 不会重新连接一个已关闭的实例。
        suite_ids = [s.id for s in suite_rows]
        ws_id = ws.id
        maya_user = zhangmin

    # 以 张敏 身份驱动 API。端点要求 suiteId，因此我们在
    # 四个种子测试集；总数必须等于种子18个用例。
    total = 0
    async with api_db.client(maya_user) as c:
        for sid in suite_ids:
            resp = await c.get(
                f"/api/v1/test-cases?suiteId={sid}&limit=100",
                headers={"X-Workspace-Id": ws_id},
            )
            assert resp.status_code == 200, resp.text
            total += len(resp.json()["items"])
    assert total == 18
