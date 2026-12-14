"""TestCase 仓储：带过滤的 keyset 列表 + 步骤加载。"""

from __future__ import annotations

import uuid  # 运行时导入：Pydantic v2 会求值字段注解
from datetime import datetime  # 运行时导入：Pydantic v2 会求值字段注解
from itertools import product
from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import selectinload
from divine_db.models.case import CaseTag, TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_db.public_id import set_workspace_id
from divine_db.repositories.base import AsyncRepository
from divine_shared.domain.enums import (
    CaseSource,
    CaseStatus,
    Priority,
    TestingApproach,
    TestLevel,
)
from divine_shared.text import derive_slug, derive_title

if TYPE_CHECKING:
    from collections.abc import Sequence


class TestCaseCreate(BaseModel):
    __test__ = False  # 不是 pytest 测试类（名字以 "Test" 开头）

    suite_id: str
    name: str
    # 展示标题 + 技术 slug（docs/DATA_MODEL.md §3.4）。DTO 上可选：
    # 调用方只传 ``name`` 时，:meth:`TestCaseRepo.create` 会在服务端
    # 推导它们，于是行上的 ``title`` 永不缺失。
    title: str | None = None
    slug: str | None = None
    source: CaseSource
    # 可选：``before_insert`` 监听器（divine_db.public_id）从按工作区的
    # ``TC`` 序列填充它。调用方仍可为播种脚本 / 迁移固定一个值 ——
    # 当 public_id 已设置时监听器是幂等的。
    public_id: str | None = None
    description: str | None = None
    preconditions: str | None = None
    status: CaseStatus = CaseStatus.ACTIVE
    priority: Priority = Priority.P2
    # 生成来源 + 自动化关联（阶段 2 生命周期摄入）。
    generated_by: str | None = None
    generated_from: dict[str, object] | None = None
    automation_file_path: str | None = None
    automation_code: str | None = None
    testing_approach: TestingApproach | None = None
    test_level: TestLevel | None = None
    framework: str | None = None
    strategy_id: str | None = None


class TestCaseUpdate(BaseModel):
    __test__ = False  # 不是 pytest 测试类（名字以 "Test" 开头）

    name: str | None = None
    title: str | None = None
    slug: str | None = None
    description: str | None = None
    preconditions: str | None = None
    source: CaseSource | None = None
    status: CaseStatus | None = None
    priority: Priority | None = None
    # 自动化关联 + 反规范化的最近运行指针（由运行摄入设置）。
    automation_file_path: str | None = None
    automation_code: str | None = None
    testing_approach: TestingApproach | None = None
    test_level: TestLevel | None = None
    framework: str | None = None
    strategy_id: str | None = None
    last_run_id: str | None = None
    last_run_result: str | None = None
    last_run_at: datetime | None = None
    last_failure_reason: str | None = None
    last_duration_ms: int | None = None
    # 阶段 2b 审核状态门禁：draft/approved + 审计指针。
    automation_status: str | None = None
    automation_reviewed_at: datetime | None = None
    automation_reviewed_by: uuid.UUID | None = None


class TestCaseRepo(AsyncRepository[TestCase, TestCaseCreate, TestCaseUpdate]):
    __test__ = False  # 不是 pytest 测试类（名字以 "Test" 开头）
    model = TestCase

    async def create(  # type: ignore[override]
        self, dto: TestCaseCreate, *, workspace_id: str
    ) -> TestCase:
        """创建测试用例，把 ``public_id`` 交给 ``before_insert`` 监听器。

        ``workspace_id`` 是必需的（并作为瞬态属性挂在实例
        上），好让监听器挑对 ``pubid_<ws>_TC`` 序列。
        签名有意偏离 :class:`AsyncRepository.create`
        （LSP 覆写）—— 基类缺少本生成器所需的
        工作区上下文。

        """
        data = dto.model_dump(exclude_unset=True)
        # 服务端推导 —— 只发技术 ``name`` 的发布方仍会得到
        # 人类可读的 ``title`` + 保留的 ``slug``（绝不让前端
        # 去猜）。
        if not data.get("title"):
            data["title"] = derive_title(dto.name)
        if "slug" not in data:
            data["slug"] = derive_slug(dto.name)
        row = TestCase(**data, workspace_id=workspace_id)
        set_workspace_id(row, workspace_id)
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_by_suite_filtered(
        self,
        suite_id: str,
        *,
        status: CaseStatus | None = None,
        source: CaseSource | None = None,
        priority: Priority | None = None,
        testing_approach: TestingApproach | None = None,
        tag: str | None = None,
        q: str | None = None,
        cursor: tuple[datetime, str] | None = None,
        limit: int = 20,
        include_deleted: bool = False,
    ) -> tuple[Sequence[TestCase], tuple[datetime, str] | None]:
        stmt = select(TestCase).where(TestCase.suite_id == suite_id)
        if not include_deleted:
            stmt = stmt.where(TestCase.deleted_at.is_(None))
        if status is not None:
            stmt = stmt.where(TestCase.status == status)
        if source is not None:
            stmt = stmt.where(TestCase.source == source)
        if priority is not None:
            stmt = stmt.where(TestCase.priority == priority)
        if testing_approach is not None:
            stmt = stmt.join(Suite, Suite.id == TestCase.suite_id).where(
                func.coalesce(
                    TestCase.testing_approach,
                    Suite.default_testing_approach,
                    TestingApproach.BLACK_BOX,
                )
                == testing_approach
            )
        if tag is not None:
            stmt = stmt.where(TestCase.id.in_(select(CaseTag.case_id).where(CaseTag.tag == tag)))
        if q is not None:
            pattern = f"%{q}%"
            stmt = stmt.where(or_(TestCase.title.ilike(pattern), TestCase.name.ilike(pattern)))
        if cursor is not None:
            cursor_ts, cursor_id = cursor
            stmt = stmt.where(
                (TestCase.created_at < cursor_ts)
                | ((TestCase.created_at == cursor_ts) & (TestCase.id < cursor_id))
            )
        stmt = stmt.order_by(TestCase.created_at.desc(), TestCase.id.desc()).limit(limit + 1)

        rows = list((await self.session.scalars(stmt)).all())
        return self._paginate(rows, limit)

    async def get_steps(self, case_id: str) -> Sequence[TestStep]:
        stmt = select(TestStep).where(TestStep.case_id == case_id).order_by(TestStep.order.asc())
        return (await self.session.scalars(stmt)).all()

    async def get_tags(self, case_id: str) -> list[str]:
        """返回用例的标签字符串，按字母序以获得稳定输出。"""
        stmt = select(CaseTag.tag).where(CaseTag.case_id == case_id).order_by(CaseTag.tag.asc())
        return list((await self.session.scalars(stmt)).all())

    async def get_by_public_id(  # type: ignore[override]  # tenant-scoped: adds required workspace_id vs base
        self, public_id: str, workspace_id: str
    ) -> TestCase | None:
        """按按工作区公共 id（``TC-1000``）解析未删除的用例。

        公共 id 按工作区唯一，所以查找经用例的
        ``suite → project → workspace`` 链限定作用域。没有存活的用例
        匹配时返回 ``None``（调用方抛 404）。签名有意偏离
        :class:`AsyncRepository.get_by_public_id`（LSP 覆写）——
        基类缺少本作用域查找所需的工作区上下文，与 ``create`` 同理。

        """
        stmt = (
            select(TestCase)
            .join(Suite, Suite.id == TestCase.suite_id)
            .join(Project, Project.id == Suite.project_id)
            .where(
                TestCase.public_id == public_id,
                Project.workspace_id == workspace_id,
                TestCase.deleted_at.is_(None),
            )
        )
        return (await self.session.scalars(stmt)).first()

    async def list_by_project(self, project_id: str) -> Sequence[TestCase]:
        """某项目（经其测试集）的全部未删除用例 —— 供矩阵使用。"""
        stmt = (
            select(TestCase)
            .join(Suite, Suite.id == TestCase.suite_id)
            .where(Suite.project_id == project_id, TestCase.deleted_at.is_(None))
            .order_by(TestCase.public_id.asc())
        )
        return (await self.session.scalars(stmt)).all()

    async def list_by_workspace(self, workspace_id: str) -> Sequence[TestCase]:
        """经 suite → project 链取某工作区的每个未删除用例。

        整个工作区一次查询 —— 只需扫描或
        过滤用例的调用方（例如 agent 的 ``cases.search`` 工具）否则
        会逐项目循环，每个项目发一次查询。

        """
        stmt = (
            select(TestCase)
            .join(Suite, Suite.id == TestCase.suite_id)
            .join(Project, Project.id == Suite.project_id)
            .where(Project.workspace_id == workspace_id, TestCase.deleted_at.is_(None))
            .order_by(TestCase.public_id.asc())
        )
        return (await self.session.scalars(stmt)).all()

    async def list_with_steps_by_suite(self, suite_id: str) -> Sequence[TestCase]:
        stmt = (
            select(TestCase)
            .where(TestCase.suite_id == suite_id, TestCase.deleted_at.is_(None))
            .options(selectinload(TestCase.steps))
            .order_by(TestCase.created_at.desc(), TestCase.id.desc())
        )
        return (await self.session.scalars(stmt)).all()

    # -- M1d-2 步骤写入 -----------------------------------------------------

    async def replace_tags(self, case_id: str, tags: Sequence[str]) -> None:
        """整体替换用例的标签集合。

        先删除 ``case_id`` 现有的每一行 :class:`CaseTag`，再插入
        ``tags`` 中的每个去重标签（保持调用方顺序）。唯一
        约束 ``(case_id, tag)`` 会把 ``tags`` 中的重复项折叠为
        单行；我们先在 Python 里去重，于是第二次插入不会
        因单个 ``IntegrityError`` 而中止周围的事务。

        """
        await self.session.execute(delete(CaseTag).where(CaseTag.case_id == case_id))
        seen: set[str] = set()
        for tag in tags:
            if tag in seen:
                continue
            seen.add(tag)
            self.session.add(CaseTag(case_id=case_id, tag=tag))
        await self.session.flush()

    async def delete_steps(self, case_id: str) -> None:
        """删除 ``case_id`` 的每一行 :class:`TestStep`。"""
        await self.session.execute(delete(TestStep).where(TestStep.case_id == case_id))
        await self.session.flush()

    async def add_steps(self, case_id: str, steps: Sequence[TestStep]) -> None:
        """持久化 ``steps`` 中的每个步骤（调用方预先填好 ``case_id``、``order``）。"""
        for step in steps:
            step.case_id = case_id
            self.session.add(step)
        await self.session.flush()

    async def next_step_order_locked(self, case_id: str) -> int:
        """返回追加用的下一个从 0 起的 ``order``，且竞态安全。

        plan-05b 规定 ``SELECT MAX(order) FROM test_steps WHERE
        case_id=:cid FOR UPDATE`` —— 但 Postgres 拒绝在使用
        聚合的查询上用 ``FOR UPDATE``。我们通过预先锁住父
        :class:`TestCase` 行（始终唯一、始终存在）来达到同样的
        串行化效果，随后在一次读里计算 max。
        对同一用例的并发追加会在该行锁上阻塞；于是第二个
        事务中的 max 读能看到第一个事务刚插入的步骤。
        没有步骤时返回 ``0``。

        """
        await self.session.execute(
            select(TestCase.id).where(TestCase.id == case_id).with_for_update()
        )
        stmt = select(func.max(TestStep.order)).where(TestStep.case_id == case_id)
        current_max: int | None = await self.session.scalar(stmt)
        return 0 if current_max is None else current_max + 1

    async def step_ids(self, case_id: str) -> Sequence[str]:
        """返回属于 ``case_id`` 的全部步骤 id（无顺序）。"""
        stmt = select(TestStep.id).where(TestStep.case_id == case_id)
        return list((await self.session.scalars(stmt)).all())

    async def get_steps_by_ids(self, case_id: str, ids: Sequence[str]) -> Sequence[TestStep]:
        """返回 ``id`` 在 ``ids`` 中且属于 ``case_id`` 的步骤。"""
        if not ids:
            return []
        stmt = select(TestStep).where(TestStep.case_id == case_id, TestStep.id.in_(list(ids)))
        return list((await self.session.scalars(stmt)).all())

    # -- M1d-3 软删除 + 恢复 -----------------------------------------

    async def get_by_id_including_deleted(self, case_id: str) -> TestCase | None:
        """按 id 返回用例，不带 ``deleted_at IS NULL`` 默认过滤。

        :meth:`AsyncRepository.get_by_id` 会过滤掉墓碑；M1d-3 的
        恢复 + 幂等路径需要暴露它们，好让服务判断
        是 ``404``（行从未存在）还是 ``204``（行当前已删除 /
        已经是活跃）。

        """
        stmt = select(TestCase).where(TestCase.id == case_id)
        row: TestCase | None = await self.session.scalar(stmt)
        return row

    async def mark_deleted(self, case_id: str, *, deleted_at: datetime) -> bool:
        """若 ``case_id`` 当前为 ``NULL``，则设置 ``deleted_at``。

        行从活跃转为已删除时返回 ``True``，已被墓碑（或不
        存在）时返回 ``False``。调用方用这个布尔值驱动幂等：
        未发生转换意味着重复的 DELETE，按
        ``docs/API.md §3.3`` 应映射为 404。

        """
        case = await self.get_by_id_including_deleted(case_id)
        if case is None or case.deleted_at is not None:
            return False
        case.deleted_at = deleted_at
        await self.session.flush()
        return True

    # -- M1d-7 批量更新 ----------------------------------------------------

    async def list_active_by_ids(self, ids: Sequence[str]) -> Sequence[TestCase]:
        """返回匹配 ``ids`` 的活跃（非墓碑）:class:`TestCase` 行。

        顺序未定义 —— 调用方按 id 索引。空输入 → 空结果，
        不往返 DB。

        """
        if not ids:
            return []
        stmt = (
            select(TestCase)
            .options(selectinload(TestCase.steps))
            .where(TestCase.id.in_(list(ids)), TestCase.deleted_at.is_(None))
        )
        return list((await self.session.scalars(stmt)).all())

    async def workspace_ids_for(self, ids: Sequence[str]) -> dict[str, str]:
        """为 ``ids`` 中每个用例返回 ``{case_id: workspace_id}``。

        经 ``test_cases -> suites -> projects`` 解析工作区。缺失的
        id 从映射中省略（调用方当作 404）。供
        批量更新用一次查询对跨工作区 id 快速失败。

        """
        if not ids:
            return {}
        stmt = (
            select(TestCase.id, Project.workspace_id)
            .join(Suite, Suite.id == TestCase.suite_id)
            .join(Project, Project.id == Suite.project_id)
            .where(TestCase.id.in_(list(ids)))
        )
        rows = (await self.session.execute(stmt)).all()
        return {case_id: ws_id for case_id, ws_id in rows}

    async def suite_workspace_id(self, suite_id: str) -> str | None:
        """返回拥有 ``suite_id`` 的工作区 id（缺失时为 ``None``）。

        对单个测试集镜像 :meth:`workspace_ids_for`；供
        ``move_to_suite`` 批量动作在变更前校验目标。
        过滤已墓碑的测试集 —— 不允许把用例
        移入已删除的测试集。

        """
        stmt = (
            select(Project.workspace_id)
            .join(Suite, Suite.project_id == Project.id)
            .where(Suite.id == suite_id, Suite.deleted_at.is_(None))
        )
        ws_id: str | None = await self.session.scalar(stmt)
        return ws_id

    async def bulk_soft_delete(self, ids: Sequence[str], *, deleted_at: datetime) -> Sequence[str]:
        """用一条语句把 ``ids`` 中每个活跃用例标为墓碑。

        返回发生转换的 id（已被墓碑的行
        跳过）。使用 ``UPDATE … WHERE deleted_at IS NULL``，于是该操作
        在 SQL 层就是幂等的。

        """
        if not ids:
            return []
        stmt = (
            update(TestCase)
            .where(TestCase.id.in_(list(ids)), TestCase.deleted_at.is_(None))
            .values(deleted_at=deleted_at)
            .returning(TestCase.id)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def bulk_move_to_suite(
        self, ids: Sequence[str], *, target_suite_id: str
    ) -> Sequence[str]:
        """把 ``ids`` 中每个活跃用例改挂到 ``target_suite_id``。

        返回实际被移动的 id（跳过已在目标中或已墓碑的
        行）。按 plan-05b Task M1d-7（「重置测试集内顺序」），
        ``order_in_suite`` 被重置为 ``0``，于是被移动的用例
        落在新测试集排序的顶部 —— FE 之后可通过正常的
        拖拽重排流程重新排序。

        """
        if not ids:
            return []
        stmt = (
            update(TestCase)
            .where(TestCase.id.in_(list(ids)), TestCase.deleted_at.is_(None))
            .values(suite_id=target_suite_id, order_in_suite=0)
            .returning(TestCase.id)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def bulk_set_priority(self, ids: Sequence[str], *, priority: Priority) -> Sequence[str]:
        """为 ``ids`` 中每个活跃用例设置 ``priority``。

        返回受影响的 id。使用单条 ``UPDATE``，于是审计
        监听器在一次 flush 内看到整个批次。

        """
        if not ids:
            return []
        stmt = (
            update(TestCase)
            .where(TestCase.id.in_(list(ids)), TestCase.deleted_at.is_(None))
            .values(priority=priority)
            .returning(TestCase.id)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def bulk_add_tags(self, ids: Sequence[str], *, tags: Sequence[str]) -> Sequence[str]:
        """为 ``ids`` 中每个用例添加 ``tags``（经唯一约束去重）。

        返回至少获得一个新标签的 id。用例上已存在的
        标签被跳过（不产生重复的 :class:`CaseTag` 行）。
        ``tags`` 本身先在 Python 中去重，于是我们绝不会
        发出同一批次内的重复项。

        """
        if not ids or not tags:
            return []
        # 每个用例的现有标签集（一次加载，而不是 N 次查询）。
        existing_stmt = select(CaseTag.case_id, CaseTag.tag).where(CaseTag.case_id.in_(list(ids)))
        existing = set((await self.session.execute(existing_stmt)).all())
        requested = set(product(ids, dict.fromkeys(tags)))
        missing = requested - existing
        self.session.add_all(CaseTag(case_id=case_id, tag=tag) for case_id, tag in missing)
        affected = {case_id for case_id, _tag in missing}
        if affected:
            await self.session.flush()
        return list(affected)

    async def bulk_remove_tags(self, ids: Sequence[str], *, tags: Sequence[str]) -> Sequence[str]:
        """从 ``ids`` 中每个用例移除 ``tags``。

        返回至少移除一个匹配标签的 id。用例上不存在的测试
        对该用例是静默空操作（按 plan-05b
        ``test_bulk_remove_tags_no_op_if_tag_absent``）。

        """
        if not ids or not tags:
            return []
        existing_stmt = select(CaseTag.case_id).where(
            CaseTag.case_id.in_(list(ids)), CaseTag.tag.in_(list(tags))
        )
        affected = list(set((await self.session.scalars(existing_stmt)).all()))
        del_stmt = delete(CaseTag).where(
            CaseTag.case_id.in_(list(ids)), CaseTag.tag.in_(list(tags))
        )
        await self.session.execute(del_stmt)
        await self.session.flush()
        return affected

    async def clear_deleted(self, case_id: str) -> bool | None:
        """清除 ``case_id`` 上的 ``deleted_at``。

        行从已删除转为活跃时返回 ``True``，行存在但已
        活跃时返回 ``False``（幂等的重复恢复），不存在该行时
        返回 ``None``。调用方把 ``None`` 翻成 404，
        并按 ``docs/API.md §3.3`` 把任一布尔值接受为 204。

        """
        case = await self.get_by_id_including_deleted(case_id)
        if case is None:
            return None
        if case.deleted_at is None:
            return False
        case.deleted_at = None
        await self.session.flush()
        return True
