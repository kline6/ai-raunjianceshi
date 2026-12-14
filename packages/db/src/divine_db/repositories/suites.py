"""Suite 仓储。"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from itertools import groupby
from typing import TYPE_CHECKING, cast

from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_db.models.requirement import RequirementLink
from divine_db.models.variable import SuiteVariable, WorkspaceVariable
from divine_db.repositories.base import AsyncRepository
from divine_shared.domain.enums import TestingApproach
from divine_shared.variable_bindings import dataset_value, template_keys
from pydantic import BaseModel
from sqlalchemy import LargeBinary, case, func, select, type_coerce, update
from sqlalchemy.orm import defer

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from sqlalchemy import ColumnElement
    from sqlalchemy.ext.asyncio import AsyncSession


def execution_dataset(rows: object) -> dict[str, object]:
    """与执行器共用数据行选择规则。未执行的数据行不影响证据。"""
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except (ValueError, RecursionError):
            return {}
    if not isinstance(rows, list) or not rows:
        return {}
    first: dict[str, object] | None = None
    for row in rows:
        if not isinstance(row, dict) or not row.get("enabled", True):
            continue
        if row.get("is_default") is True or row.get("isDefault") is True:
            return row
        if first is None:
            first = row
    if first is not None:
        return first
    # 沿用旧版执行器在全部禁用时回退到第一行的规则。
    return rows[0] if isinstance(rows[0], dict) else {}


async def load_variable_bindings(
    session: AsyncSession,
    model: type[WorkspaceVariable] | type[SuiteVariable],
    scope: ColumnElement[bool],
    *,
    keys: set[str] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """从同一行同时取得执行值和门禁版本。指定 keys 时仅读版本而不解密。

    密钥按随机化的存储密文标识版本。不能用低熵明文的公开散列做凭证。
    普通变量按值比较。忽略描述、时间戳等变化且不依赖时钟精度。
    """
    if keys is not None and not keys:
        return {}, {}
    cipher = type_coerce(model.secret_encrypted, LargeBinary).label("stored_cipher")
    stmt = select(model, cipher).where(scope)
    if keys is not None:
        stmt = stmt.where(model.key.in_(keys)).options(defer(model.secret_encrypted))
    values: dict[str, str] = {}
    versions: dict[str, str] = {}
    for row, stored in await session.execute(stmt):
        if keys is None:
            values[row.key] = row.value or ""
        versions[row.key] = (
            "encrypted:" + hashlib.sha256(stored or b"").hexdigest()
            if row.is_secret
            else "plain:" + (row.value_plain or "")
        )
    return values, versions


def gate_case_inputs(
    ordered_steps: Iterable[TestStep], datasets: Mapping[str, dict[str, object]]
) -> dict[str, tuple[str, set[str]]]:
    """分别提取定义摘要及需从测试集/工作区解析的变量名。

    忽略重新保存时变动的行 id、时间、标题、顺序编号起点及 JSON 排版。
    同一用例的步骤须连续。入参顺序就是执行顺序。
    """
    result: dict[str, tuple[str, set[str]]] = {}
    for case_id, steps in groupby(ordered_steps, key=lambda step: step.case_id):
        digest = hashlib.sha256()
        dataset = datasets.get(case_id, {})
        inputs = {
            key: value
            for key, value in dataset.items()
            if key not in {"id", "name", "description", "enabled", "is_default", "isDefault"}
        }
        digest.update(json.dumps(inputs, sort_keys=True).encode())
        keys: set[str] = set()
        for step in steps:
            code: object = step.code or None
            if step.code:
                try:
                    parsed = json.loads(step.code)
                    if isinstance(parsed, dict):
                        code = parsed
                        for part in ("arguments", "assertions"):
                            keys.update(
                                key
                                for key in template_keys(parsed.get(part))
                                if dataset_value(dataset, key) is None
                            )
                except (ValueError, RecursionError):
                    # 非 JSON 步骤保留原文参与比较。
                    code = step.code
            fields = (
                step.action,
                step.expected,
                code,
                step.data or {},
                step.mcp_provider,
                step.target_kind,
            )
            digest.update(json.dumps(fields, sort_keys=True).encode())
        result[case_id] = digest.hexdigest(), keys
    return result


def gate_case_digests(
    inputs: Mapping[str, tuple[str, set[str]]],
    versions: Mapping[str, str],
    *,
    executed: bool,
) -> dict[str, str]:
    """只纳入生效变量。无变量时兼容旧证据。历史执行记录不回写。"""
    result: dict[str, str] = {}
    for case_id, (definition, keys) in inputs.items():
        if not keys:
            result[case_id] = definition
        elif keys.issubset(versions):
            effective = {key: versions[key] for key in keys}
            payload = json.dumps([definition, effective], sort_keys=True).encode()
            result[case_id] = hashlib.sha256(payload).hexdigest()
        elif not executed:
            # 仅 runner 进程环境可提供的值无法跨进程核验。执行侧不签发此用例
            # 的版本证据。读取侧保留该用例以防新旧运行误放行。
            result[case_id] = ""
    return result


class SuiteCreate(BaseModel):
    project_id: str
    name: str
    description: str | None = None
    order: int = 0
    default_testing_approach: TestingApproach | None = None


class SuiteUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    order: int | None = None
    default_testing_approach: TestingApproach | None = None


class SuiteRepo(AsyncRepository[Suite, SuiteCreate, SuiteUpdate]):
    model = Suite

    async def list_by_project(self, project_id: str) -> Sequence[Suite]:
        """列出某项目的活跃（未删除）测试集。

        ``deleted_at IS NULL`` 谓词命中部分索引
        ``ix_suites_project_active``（M1d-1 迁移）—— 已在
        ``test_list_suites_excludes_deleted`` 中验证。

        """
        stmt = (
            select(Suite)
            .where(Suite.project_id == project_id, Suite.deleted_at.is_(None))
            .order_by(Suite.order.asc(), Suite.created_at.desc(), Suite.id.desc())
        )
        return (await self.session.scalars(stmt)).all()

    async def get_active_by_id(self, suite_id: str) -> Suite | None:
        """返回未删除的测试集，或 ``None``。

        需要对已墓碑行操作的调用方（例如 ``restore``）使用基类仓储的
        :meth:`get_by_id` 并自行检查 ``deleted_at``。

        """
        stmt = select(Suite).where(Suite.id == suite_id, Suite.deleted_at.is_(None))
        result: Suite | None = await self.session.scalar(stmt)
        return result

    async def case_counts(self, suite_ids: Sequence[str]) -> dict[str, int]:
        """把每个测试集 id 映射到其未删除用例数（一次分组查询）。

        没有用例的测试集返回 0（调用方为缺失键补默认值）。

        """
        if not suite_ids:
            return {}
        stmt = (
            select(TestCase.suite_id, func.count(TestCase.id))
            .where(TestCase.suite_id.in_(suite_ids), TestCase.deleted_at.is_(None))
            .group_by(TestCase.suite_id)
        )
        counts: dict[str, int] = {}
        for suite_id, count in (await self.session.execute(stmt)).all():
            counts[suite_id] = count
        return counts

    async def covered_case_counts(self, suite_ids: Sequence[str]) -> dict[str, int]:
        """把测试集 id 映射到「至少关联一个需求」的用例数。

        当 ``RequirementLink`` 引用某用例时该用例即「已覆盖」；我们
        按测试集统计去重后的关联用例数（一次分组查询）。

        """
        if not suite_ids:
            return {}
        stmt = (
            select(TestCase.suite_id, func.count(func.distinct(TestCase.id)))
            .join(RequirementLink, RequirementLink.case_id == TestCase.id)
            .where(TestCase.suite_id.in_(suite_ids), TestCase.deleted_at.is_(None))
            .group_by(TestCase.suite_id)
        )
        counts: dict[str, int] = {}
        for suite_id, count in (await self.session.execute(stmt)).all():
            counts[suite_id] = count
        return counts

    # ------------------------------------------------------------------
    # M1d-4 写入辅助方法
    # ------------------------------------------------------------------

    async def active_case_ids_in_order(self, suite_id: str) -> list[str]:
        """返回 ``suite_id`` 中未删除用例的 id，按当前排序值排序。

        供重排校验器与 ``case_order`` 审计载荷使用。
        顺序是 ``(order_in_suite ASC, created_at ASC, id ASC)``，
        于是刚播种的测试集（所有 order_in_suite=0）会给出确定性的
        序列，服务可据此与提交的 ``case_order`` 做 diff。

        """
        stmt = (
            select(TestCase.id)
            .where(TestCase.suite_id == suite_id, TestCase.deleted_at.is_(None))
            .order_by(
                TestCase.order_in_suite.asc(),
                TestCase.created_at.asc(),
                TestCase.id.asc(),
            )
        )
        return list((await self.session.scalars(stmt)).all())

    async def gate_step_counts(self, suite_id: str) -> dict[str, int]:
        """按整套执行的用例顺序列出步骤数。保留零步骤的用例以防误判通过。"""
        stmt = (
            select(TestCase.id, func.count(TestStep.id))
            .outerjoin(TestStep, TestStep.case_id == TestCase.id)
            .where(TestCase.suite_id == suite_id, TestCase.deleted_at.is_(None))
            .group_by(TestCase.id, TestCase.order_in_suite, TestCase.created_at)
            .order_by(TestCase.order_in_suite, TestCase.created_at, TestCase.id)
        )
        return {case_id: count for case_id, count in (await self.session.execute(stmt)).all()}

    async def current_gate_digests(self, suite_id: str) -> dict[str, str]:
        """按当前未删除用例重算定义。步骤排序与执行器一致。"""
        active = (TestCase.suite_id == suite_id, TestCase.deleted_at.is_(None))
        cases = await self.session.execute(
            select(TestCase.id, TestCase.dataset_rows).where(*active)
        )
        datasets = {case_id: execution_dataset(rows) for case_id, rows in cases}
        steps = await self.session.scalars(
            select(TestStep)
            .join(TestCase, TestCase.id == TestStep.case_id)
            .where(*active)
            .order_by(TestStep.case_id, TestStep.order)
        )
        inputs = gate_case_inputs(steps, datasets)
        keys = {key for _, names in inputs.values() for key in names}
        _, suite = await load_variable_bindings(
            self.session, SuiteVariable, SuiteVariable.suite_id == suite_id, keys=keys
        )
        workspace_id = (
            select(Project.workspace_id)
            .join(Suite, Suite.project_id == Project.id)
            .where(Suite.id == suite_id)
            .scalar_subquery()
        )
        _, workspace = await load_variable_bindings(
            self.session,
            WorkspaceVariable,
            WorkspaceVariable.workspace_id == workspace_id,
            keys=keys.difference(suite),
        )
        return gate_case_digests(inputs, workspace | suite, executed=False)

    async def reorder_active_cases(self, suite_id: str, ordered_case_ids: Sequence[str]) -> None:
        """原子地重写测试集内每个活跃用例的 ``order_in_suite``。

        调用方必须已校验提交集合与实时集合一致
        （经 :meth:`active_case_ids_in_order`）；本辅助方法信任
        入参。一个 SQL ``CASE`` 表达式在一次可移植更新中套用所有
        排序值，而测试集谓词防止跨测试集写入。

        """
        ranks = {case_id: new_rank for new_rank, case_id in enumerate(ordered_case_ids)}
        if ranks:
            await self.session.execute(
                update(TestCase)
                .where(
                    TestCase.id.in_(ranks),
                    TestCase.suite_id == suite_id,
                    TestCase.deleted_at.is_(None),
                )
                .values(order_in_suite=case(ranks, value=TestCase.id))
            )
        await self.session.flush()

    async def count_active_children(self, suite_id: str) -> int:
        """``suite_id`` 中未删除测试用例的数量（级联前置检查）。"""
        stmt = select(func.count(TestCase.id)).where(
            TestCase.suite_id == suite_id, TestCase.deleted_at.is_(None)
        )
        result: int | None = await self.session.scalar(stmt)
        return result or 0

    async def soft_delete_with_cascade(
        self,
        suite_id: str,
        *,
        deleted_at: datetime | None = None,
    ) -> tuple[bool, list[str]]:
        """把测试集 + 其每个活跃子用例标记为软删除。

        返回 ``(suite_touched, cascaded_case_ids)``，于是调用方可以构造
        审计载荷 + WS 事件。若测试集已被墓碑，
        ``suite_touched`` 为 False —— 让操作在仓储层
        保持幂等（路由另外把「已删除」映射为 404
        处理）。使用批量 ``UPDATE`` 语句，于是每次调用
        落两次写（测试集 + 用例），而不是 ``len(cases) + 1`` 次。

        """
        stamp = deleted_at or datetime.now(tz=UTC)

        # 在批量更新之前先捕获级联集合，这样我们能在响应里审计
        # / 发出它们。按 ``id`` 升序，使级联载荷在多次测试
        # 运行之间保持稳定。
        cascaded = list(
            (
                await self.session.scalars(
                    select(TestCase.id)
                    .where(
                        TestCase.suite_id == suite_id,
                        TestCase.deleted_at.is_(None),
                    )
                    .order_by(TestCase.id.asc())
                )
            ).all()
        )

        suite_result = await self.session.execute(
            update(Suite)
            .where(Suite.id == suite_id, Suite.deleted_at.is_(None))
            .values(deleted_at=stamp)
        )
        # ``rowcount`` 在 ``CursorResult`` 上（UPDATE/DELETE 的返回值）。
        # ``execute`` 的静态类型是基类 ``Result`` Protocol，所以
        # mypy 严格模式需要一次 cast 才能暴露该属性。
        suite_touched = cast("int", getattr(suite_result, "rowcount", 0) or 0) > 0

        if suite_touched and cascaded:
            await self.session.execute(
                update(TestCase)
                .where(
                    TestCase.suite_id == suite_id,
                    TestCase.deleted_at.is_(None),
                )
                .values(deleted_at=stamp)
            )
        await self.session.flush()
        return suite_touched, cascaded

    async def restore(self, suite_id: str) -> bool:
        """清除测试集上的 ``deleted_at`` —— 子项保持墓碑状态。

        当行从已删除变为活跃时返回 ``True``；
        测试集不存在或从未被删除时返回 ``False``。
        路由把未发生转换映射为 404，以保持契约
        幂等（成功恢复后再 POST 同样返回
        204）。按 docs/API.md §328，级联是单向的：
        子用例必须经 ``POST /test-cases/:id/restore`` 逐个恢复。

        """
        result = await self.session.execute(
            update(Suite)
            .where(Suite.id == suite_id, Suite.deleted_at.is_not(None))
            .values(deleted_at=None)
        )
        await self.session.flush()
        return cast("int", getattr(result, "rowcount", 0) or 0) > 0
