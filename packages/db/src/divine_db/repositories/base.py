"""通用异步仓储 —— 集中 CRUD + keyset 分页。

每个具体仓储把 ``ModelT`` 绑定到一个 SQLAlchemy 模型，并作为类
属性提供 ``model``。服务层从不内联构造查询，而是走这些
仓储，于是 SQL 只在一处、且保持类型化。

``list_paginated`` 实现 ``(created_at, id)`` keyset（又称 seek）分页，
它在插入时保持稳定、每页 O(1)，不像 OFFSET。它要求
模型同时暴露 ``created_at`` 与 ``id`` 列（即 ``TimestampMixin``
模型）；对无时间戳的关联表调用会抛 ``AttributeError``。

模型列（``id``、``created_at``）经 ``getattr`` 访问并标注
为 ``InstrumentedAttribute``，因为 ``ModelT`` 只绑定到 ``Base``（后者
自己不声明任何列）；具体列类型在运行时解析。

"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from pydantic import BaseModel
from sqlalchemy import ColumnElement, func, select, tuple_
from sqlalchemy.orm import InstrumentedAttribute
from divine_db.base import Base

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

# 仓储过滤条件把模型列名映射到用 ``==`` 比较的标量值。
Filters = dict[str, object]


class AsyncRepository[ModelT: Base, CreateDTO: BaseModel, UpdateDTO: BaseModel]:
    """类型化的异步 CRUD 基类。子类设置 ``model`` 并添加领域辅助方法。

    使用 PEP 695 类型参数（Python 3.12+）：``ModelT`` 是 SQLAlchemy
    模型，``CreateDTO`` / ``UpdateDTO`` 是 Pydantic 写入载荷。

    """

    model: type[ModelT]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -- 列访问器 --------------------------------------------------

    def _col(self, name: str) -> InstrumentedAttribute[Any]:
        # 通用动态列访问：类型检查器不知道列的 Python 类型
        #（``ModelT`` 只绑定到 ``Base``），而 SQLAlchemy 自己的
        # 运算符重载（``==``、``.desc()``、``tuple_``）需要
        # ``InstrumentedAttribute[Any]`` 才能解析为 ``ColumnElement[bool]`` 而不是
        # ``object.__eq__``。这是数据层唯一被批准的 ``Any``。
        attr = getattr(self.model, name, None)
        if not isinstance(attr, InstrumentedAttribute):
            raise AttributeError(f"{self.model.__name__} has no column {name!r}")
        return attr

    @property
    def _id_col(self) -> InstrumentedAttribute[Any]:
        return self._col("id")

    # -- 读 --------------------------------------------------------------

    async def get_by_id(self, id: str) -> ModelT | None:
        result: ModelT | None = await self.session.scalar(
            select(self.model).where(self._id_col == id)
        )
        return result

    async def get_by_public_id(self, public_id: str) -> ModelT | None:
        column = self._col("public_id")
        result: ModelT | None = await self.session.scalar(
            select(self.model).where(column == public_id)
        )
        return result

    async def list_paginated(
        self,
        *,
        cursor: tuple[datetime, str] | None,
        limit: int = 20,
        filters: Filters | None = None,
    ) -> tuple[Sequence[ModelT], tuple[datetime, str] | None]:
        """返回一页 keyset 数据以及下一页的游标。

        按 ``(created_at, id)`` 降序。抓取 ``limit + 1`` 行
        以判断是否还有下一页：若有，多出的行被丢弃，
        其前一行的 ``(created_at, id)`` 成为 ``next_cursor``；
        否则 ``next_cursor`` 为 ``None``。

        """
        created_at = self._col("created_at")
        id_col = self._id_col
        stmt = select(self.model)
        for clause in self._filter_clauses(filters):
            stmt = stmt.where(clause)
        if cursor is not None:
            stmt = stmt.where(tuple_(created_at, id_col) < cursor)
        stmt = stmt.order_by(created_at.desc(), id_col.desc()).limit(limit + 1)

        rows = list((await self.session.scalars(stmt)).all())
        return self._paginate(rows, limit)

    async def count(self, filters: Filters | None = None) -> int:
        stmt = select(func.count()).select_from(self.model)
        for clause in self._filter_clauses(filters):
            stmt = stmt.where(clause)
        result = await self.session.scalar(stmt)
        return result or 0

    # -- 写 -------------------------------------------------------------

    async def create(self, dto: CreateDTO) -> ModelT:
        row = self.model(**dto.model_dump(exclude_unset=True))
        self.session.add(row)
        await self.session.flush()
        return row

    async def update(self, id: str, dto: UpdateDTO) -> ModelT | None:
        row = await self.get_by_id(id)
        if row is None:
            return None
        for field, value in dto.model_dump(exclude_unset=True).items():
            if value is not None:
                setattr(row, field, value)
        await self.session.flush()
        return row

    async def soft_delete(self, id: str) -> bool:
        if not hasattr(self.model, "deleted_at"):
            raise AttributeError(f"{self.model.__name__} has no deleted_at column")
        row = await self.get_by_id(id)
        if row is None:
            return False
        row.deleted_at = datetime.now(tz=UTC)  # type: ignore[attr-defined]
        await self.session.flush()
        return True

    # -- 内部 ----------------------------------------------------------

    def _paginate(
        self, rows: list[ModelT], limit: int
    ) -> tuple[Sequence[ModelT], tuple[datetime, str] | None]:
        if len(rows) > limit:
            page = rows[:limit]
            last = page[-1]
            next_cursor: tuple[datetime, str] | None = (
                cast("datetime", getattr(last, "created_at")),  # noqa: B009
                cast("str", getattr(last, "id")),  # noqa: B009
            )
            return page, next_cursor
        return rows, None

    def _filter_clauses(self, filters: Filters | None) -> list[ColumnElement[bool]]:
        if not filters:
            return []
        clauses: list[ColumnElement[bool]] = []
        for key, value in filters.items():
            clauses.append(self._col(key) == value)
        return clauses
