"""执行器与发布门禁共用同一模板语法、数据行优先级。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

VARIABLE_PATTERN = re.compile(r"\{\{([a-zA-Z0-9_.-]+)\}\}|\$\{([a-zA-Z0-9_.-]+)\}")


def dataset_value(row: Mapping[str, object], key: str) -> str | None:
    """None 表示未提供。显式空值解析为空字符串并遮蔽下层变量。"""
    values = row.get("values")
    if isinstance(values, dict) and key in values:
        value = values[key]
    elif key in row and key not in {"values", "id", "name", "description", "enabled"}:
        value = row[key]
    else:
        return None
    return "" if value is None else str(value)


def template_keys(data: object) -> Iterator[str]:
    """与执行器相同。仅解析嵌套参数值而不对字典键做插值。"""
    if isinstance(data, str):
        for match in VARIABLE_PATTERN.finditer(data):
            yield match.group(1) or match.group(2)
    elif isinstance(data, dict):
        for value in data.values():
            yield from template_keys(value)
    elif isinstance(data, list):
        for item in data:
            yield from template_keys(item)
