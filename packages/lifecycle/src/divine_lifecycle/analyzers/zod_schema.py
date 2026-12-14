"""极简 Zod schema 读取器 —— 提取创建载荷的字段形状。

让后端导出器在没有 LLM 的情况下合成*合法*请求体（使生成的 CRUD 测试真正通过）。
解析 ``export const xSchema = z.object({…})`` 代码块，读取每个字段的基础类型以及
``optional``/``int``/``min`` 标记。实现是启发式的，并刻意保守：无法识别的结构跳过。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

_SCHEMA_RE = re.compile(r"""export\s+const\s+(?P<name>\w+)\s*=\s*z\.object\(\{""")
# 字段以 `<name>: z` 开头 —— 基础类型可能出现在下一行
# （`stock: z\n  .number()`），所以这里只锚定 `z`，类型再从字段
# 片段中读取。
_FIELD_START_RE = re.compile(r"""(?P<name>\b\w+)\s*:\s*z\b""")
_BASE_TYPE_RE = re.compile(
    r"""\.\s*(?P<type>string|number|boolean|date|array|enum|object|coerce)\b"""
)


@dataclass(frozen=True)
class ZodField:
    name: str
    base_type: str  # 取值 string | number | boolean | ...
    required: bool
    is_int: bool
    min_value: float | None


def _extract_object_body(text: str, open_index: int) -> str:
    """返回从 open_index 开始、位于 ``z.object({`` … ``})`` 之间的子串。"""
    depth = 0
    i = open_index
    start = -1
    while i < len(text):
        ch = text[i]
        if ch == "{":
            depth += 1
            if depth == 1:
                start = i + 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i]
        i += 1
    return ""


def _parse_fields(body: str) -> list[ZodField]:
    starts = list(_FIELD_START_RE.finditer(body))
    fields: list[ZodField] = []
    for idx, m in enumerate(starts):
        seg_end = starts[idx + 1].start() if idx + 1 < len(starts) else len(body)
        segment = body[m.start() : seg_end]
        name = m.group("name")
        type_match = _BASE_TYPE_RE.search(segment)
        if type_match is None:
            continue  # 不是真实字段（例如嵌套的选项对象）
        base = type_match.group("type")
        if base == "coerce":
            inner = _BASE_TYPE_RE.search(segment[type_match.end() :])
            base = inner.group("type") if inner else "number"
        required = ".optional(" not in segment and ".nullable(" not in segment
        is_int = ".int(" in segment
        min_value: float | None = None
        mm = re.search(r"\.min\(\s*([0-9]+(?:\.[0-9]+)?)", segment)
        if mm:
            min_value = float(mm.group(1))
        fields.append(
            ZodField(
                name=name, base_type=base, required=required, is_int=is_int, min_value=min_value
            )
        )
    return fields


def find_create_schema(project_path: Path, resource: str) -> list[ZodField]:
    """查找 ``resource``（例如 'products'）的创建载荷字段。

    查找名字中包含 'create' 以及该资源单数/复数形式的 schema
    （资源 ``products`` 对应 ``createProductSchema``）。找不到时回退到
    第一个 ``create*Schema``。
    """
    src = project_path / "src"
    if not src.is_dir():
        src = project_path
    singular = resource[:-1] if resource.endswith("s") else resource
    best: list[ZodField] | None = None
    fallback: list[ZodField] | None = None

    for f in sorted(src.rglob("*.ts")):
        if ".d.ts" in f.name:
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        for m in _SCHEMA_RE.finditer(text):
            name = m.group("name")
            body = _extract_object_body(text, m.end() - 1)
            fields = _parse_fields(body)
            if not fields:
                continue
            lname = name.lower()
            if "create" in lname and (singular in lname or resource in lname):
                best = fields
            elif "create" in lname and fallback is None:
                fallback = fields
    return best if best is not None else (fallback or [])


def sample_value(field: ZodField, unique_token: str) -> object:
    """为一个字段生成合法的 Python 值（用于构造请求体）。"""
    if field.base_type == "string":
        if field.name.lower() == "sku":
            return f"SKU-{unique_token}"
        if field.name.lower() in {"email"}:
            return f"user_{unique_token}@example.com"
        min_len = int(field.min_value or 0)
        base = f"Divine {field.name.title()}"
        return base if len(base) >= min_len else base + "x" * (min_len - len(base))
    if field.base_type == "number":
        base_num = field.min_value if field.min_value is not None else 1
        return int(base_num) + 9 if field.is_int else float(base_num) + 9.99
    if field.base_type == "boolean":
        return True
    return f"val_{unique_token}"
