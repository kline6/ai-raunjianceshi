"""public_id 的唯一性必须是 PER-WORKSPACE，而不是全局（dogfood 阻塞项 #3）。

``generate_public_id`` 为每个工作区生成 PER-WORKSPACE 的 ``TC-N`` 序列（每个工作区重启从 1 开始），但 ``test_cases.public_id`` 被声明为 ``unique=True``（全局），因此任何第二个工作区中的第一个用例与第一个工作区的 ``TC-1`` 发生冲突 → ``POST /test-cases`` 返回 500。修复方法是将唯一性改为复合唯一 ``(``workspace_id, public_id``)``，这样两个工作区可以各自拥有 ``TC-1``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from divine_db.models.project import Project, Suite
from divine_db.models.workspace import Workspace
from divine_db.repositories.test_cases import TestCaseCreate, TestCaseRepo
from divine_shared.domain.enums import CaseSource

if TYPE_CHECKING:
    from api_harness import ApiDb


@pytest.mark.asyncio
async def test_first_case_in_two_workspaces_does_not_collide(api_db: ApiDb) -> None:
    async with api_db.maker() as session:
        ws_a = Workspace(slug="pid-ws-a", name="A")
        ws_b = Workspace(slug="pid-ws-b", name="B")
        session.add_all([ws_a, ws_b])
        await session.flush()

        proj_a = Project(workspace_id=ws_a.id, slug="p", name="P")
        proj_b = Project(workspace_id=ws_b.id, slug="p", name="P")
        session.add_all([proj_a, proj_b])
        await session.flush()

        suite_a = Suite(project_id=proj_a.id, name="S")
        suite_b = Suite(project_id=proj_b.id, name="S")
        session.add_all([suite_a, suite_b])
        await session.flush()

        repo = TestCaseRepo(session)
        case_a = await repo.create(
            TestCaseCreate(suite_id=suite_a.id, name="a", source=CaseSource.MANUAL),
            workspace_id=ws_a.id,
        )
        # 在修复之前，这引发了IntegrityError（公共ID的全局唯一性）。
        case_b = await repo.create(
            TestCaseCreate(suite_id=suite_b.id, name="b", source=CaseSource.MANUAL),
            workspace_id=ws_b.id,
        )
        await session.commit()

    # 每个工作区拥有独立的TC序列（从1000开始），因此两个
    # 工作区的第一个用例共享同一个工作区公共ID但共存——复合的（workspace_id, public_id）唯一性使它们能够共存，而旧的全局唯一性导致了500错误。
    # """公共ID的唯一性必须是PER-WORKSPACE，而不是全局（狗粮阻塞问题#3）。
    # `generate_public_id` 为每个工作区生成`TC-N`序列（每个工作区从1开始），但`test_cases.public_id`被声明为`unique=True`（全局），因此任何第二个工作区的第一个用例与第一个工作区的`TC-1`发生了冲突 → `POST /test-cases`返回500。修复方法是使用复合唯一性`（workspace_id, public_id）`，这样两个工作区可以各自拥有一个`TC-1`。"""
    assert case_a.public_id == "TC-1000"
    assert case_b.public_id == "TC-1000"
    assert case_a.workspace_id == ws_a.id
    assert case_b.workspace_id == ws_b.id
