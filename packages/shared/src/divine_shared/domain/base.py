"""基础 Pydantic v2 领域模型（docs/DATA_MODEL.md §2）。

领域模型 **与数据库无关** —— 不 import SQLAlchemy。服务 /
仓储层负责 ORM 行 ↔ 领域模型的双向映射。``from_attributes=True`` 使
领域模型可以直接由 ORM 行构建。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class DomainModel(BaseModel):
    """每个 Divine 领域模型的公共配置。"""

    model_config = ConfigDict(
        from_attributes=True,
        str_strip_whitespace=True,
        populate_by_name=True,
        use_enum_values=False,
    )
