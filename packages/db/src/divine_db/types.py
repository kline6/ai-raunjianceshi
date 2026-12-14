"""跨方言可移植的列类型（PostgreSQL + SQLite）。"""

from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Text, TypeDecorator
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect

# PostgreSQL 上用 JSONB，SQLite/其他方言上用文本 JSON。
PortableJSON = JSON().with_variant(JSONB(astext_type=Text()), "postgresql")


class UtcDateTime(TypeDecorator[datetime]):
    """始终确保 timezone=True、并在读写时强制 UTC 时区的 DateTime 类型。

    SQLite 上原生 DateTime 从数据库读回时会丢失 tzinfo。
    UtcDateTime 保证任何从 SQLite 或 PostgreSQL 加载/存入的
    datetime 都是带时区的 UTC datetime。

    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=UTC)
            return value.astimezone(UTC)
        return value

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=UTC)
            return value.astimezone(UTC)
        return value
