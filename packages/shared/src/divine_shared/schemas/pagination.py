"""只读 REST 端点共用的游标分页包装。

线上形状是 ``{"items": [...], "meta": {"nextCursor": <str|null>, "limit": N}}``。
``nextCursor`` 是不透明的 keyset token（见 ``divine_db.repositories.cursor``）；
客户端在下一个请求里原样把它回传。``Page`` 是 PEP 695 泛型，
因此每个 router 自己声明元素类型（``Page[ProjectPublic]`` 等）。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PageMeta(BaseModel):
    """分页元数据：下一个游标（耗尽时为 ``null``）+ 页大小。"""

    model_config = ConfigDict(populate_by_name=True)

    next_cursor: str | None = Field(default=None, alias="nextCursor")
    limit: int


class Page[T](BaseModel):
    """一页 ``items`` 的 keyset 结果，外加下一页要用的游标。"""

    items: list[T]
    meta: PageMeta


class CursorParams(BaseModel):
    """通用游标查询模型：不透明的 ``cursor`` token + 有界的 ``limit``。"""

    cursor: str | None = None
    limit: int = Field(default=20, ge=1, le=100)
