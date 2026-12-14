"""代码导出服务——从 step.code 生成可运行的测试脚本（M2-12）。

支持三种目标框架：
  * ``playwright``（默认）——TypeScript Playwright 测试。
  * ``cypress``——JavaScript Cypress 规格。
  * ``selenium``——Python Selenium 测试。

没有 ``code`` 字段的步骤会渲染为 ``# TODO`` / ``// TODO`` 注释，
使不完整的测试用例也能干净导出而不报校验错误。

API 契约：docs/API.md §3.18。不需要 LLM。
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from divine_db.models.case import TestCase, TestStep
from divine_db.models.code_export import CodeExport

_VALID_TARGETS: frozenset[str] = frozenset({"playwright", "cypress", "selenium"})

_EXT: dict[str, str] = {
    "playwright": ".spec.ts",
    "cypress": ".cy.js",
    "selenium": ".py",
}


class UnsupportedTargetError(ValueError):
    """*target* 不是可识别的框架名时抛出。"""

    def __init__(self, target: str) -> None:
        super().__init__(f"unsupported export target: {target!r}")
        self.target = target


def generate_export(
    case: TestCase,
    steps: list[TestStep],
    target: str,
    *,
    user_id: uuid.UUID | None = None,
) -> CodeExport:
    """构造 :class:`CodeExport` ORM 行（尚未加入会话）。

        调用方负责 ``session.add(row)`` 与
        ``await session.commit()``，使该行参与外层
        请求事务。

        未知的 *target* 字符串抛 :class:`UnsupportedTargetError`。
    """
    if target not in _VALID_TARGETS:
        raise UnsupportedTargetError(target)

    generators = {
        "playwright": _playwright,
        "cypress": _cypress,
        "selenium": _selenium,
    }
    code_text = generators[target](case, steps)

    return CodeExport(
        case_id=case.id,
        target=target,
        exported_code_text=code_text,
        user_id=user_id,
    )


def export_filename(case: TestCase, target: str) -> str:
    """返回 *target* 对应的 ``Content-Disposition`` 文件名。"""
    ext = _EXT.get(target, ".txt")
    return f"{case.public_id}{ext}"


# ---------------------------------------------------------------------------
# 私有生成器
# ---------------------------------------------------------------------------


def _js_str(s: str) -> str:
    escaped = s.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug or "test"


def _active_dataset_rows(case: TestCase) -> list[dict[str, Any]] | None:
    """None means an ordinary case; [] means the user disabled every row."""
    rows = getattr(case, "dataset_rows", None)
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except json.JSONDecodeError:
            return None
    if not isinstance(rows, list) or not rows:
        return None
    return [row for row in rows if row.get("__enabled", True) and row.get("enabled", True)]


def _playwright(case: TestCase, steps: list[TestStep]) -> str:
    active_rows = _active_dataset_rows(case)
    lines: list[str] = [
        "import { test, expect } from '@playwright/test';",
        "",
    ]
    if active_rows is not None:
        if not active_rows:
            title = _js_str(f"{case.name}: All dataset rows are disabled")
            return "import { test } from '@playwright/test';\n\n" + f"test.skip({title}, () => {{}});\n"
        clean_rows = []
        for r in active_rows:
            raw_vals = (r.get("values") if isinstance(r.get("values"), dict) else r) or {}
            clean_rows.append({k: v for k, v in raw_vals.items() if not k.startswith("__")})
        lines.append(f"const dataset = {json.dumps(clean_rows, indent=2)};")
        lines.append("")
        lines.append("dataset.forEach((data, index) => {")
        escaped_title = _js_str(case.name)[1:-1]
        lines.append(f"  test(`{escaped_title} [row ${{index + 1}}]`, async ({{ page }}) => {{")
        for step in steps:
            lines.append(f"    // {step.action}")
            if step.expected:
                lines.append(f"    // Expected: {step.expected}")
            if step.code:
                for code_line in step.code.splitlines():
                    lines.append(f"    {code_line}")
            else:
                lines.append("    // TODO: no code defined for this step")
            lines.append("")
        lines.append("  });")
        lines.append("});")
    else:
        lines.append(f"test({_js_str(case.name)}, async ({{ page }}) => {{")
        for step in steps:
            lines.append(f"  // {step.action}")
            if step.expected:
                lines.append(f"  // Expected: {step.expected}")
            if step.code:
                for code_line in step.code.splitlines():
                    lines.append(f"  {code_line}")
            else:
                lines.append("  // TODO: no code defined for this step")
            lines.append("")
        lines.append("});")
    return "\n".join(lines) + "\n"


def _cypress(case: TestCase, steps: list[TestStep]) -> str:
    active_rows = _active_dataset_rows(case)
    lines: list[str] = [
        f"describe({_js_str(case.name)}, () => {{",
    ]
    if active_rows is not None:
        if not active_rows:
            lines.extend(["  it.skip('All dataset rows are disabled', () => {});", "});"])
            return "\n".join(lines) + "\n"
        clean_rows = []
        for r in active_rows:
            raw_vals = (r.get("values") if isinstance(r.get("values"), dict) else r) or {}
            clean_rows.append({k: v for k, v in raw_vals.items() if not k.startswith("__")})
        lines.append(f"  const dataset = {json.dumps(clean_rows, indent=2)};")
        lines.append("")
        lines.append("  dataset.forEach((data, index) => {")
        lines.append("    it(`should execute all steps [row ${index + 1}]`, () => {")
        for step in steps:
            lines.append(f"      // {step.action}")
            if step.expected:
                lines.append(f"      // Expected: {step.expected}")
            if step.code:
                for code_line in step.code.splitlines():
                    lines.append(f"      {code_line}")
            else:
                lines.append("      // TODO: no code defined for this step")
            lines.append("")
        lines.append("    });")
        lines.append("  });")
    else:
        lines.append("  it('should execute all steps', () => {")
        for step in steps:
            lines.append(f"    // {step.action}")
            if step.expected:
                lines.append(f"    // Expected: {step.expected}")
            if step.code:
                for code_line in step.code.splitlines():
                    lines.append(f"    {code_line}")
            else:
                lines.append("    // TODO: no code defined for this step")
            lines.append("")
        lines.append("  });")
    lines.append("});")
    return "\n".join(lines) + "\n"


def _selenium(case: TestCase, steps: list[TestStep]) -> str:
    slug = _slugify(case.name)
    lines: list[str] = [
        "import pytest",
        "from selenium import webdriver",
        "from selenium.webdriver.common.by import By",
        "",
        "",
    ]
    active_rows = _active_dataset_rows(case)
    dataset_schema = getattr(case, "dataset_schema", None)
    if isinstance(dataset_schema, str):
        try:
            dataset_schema = json.loads(dataset_schema)
        except Exception:
            dataset_schema = None
    if active_rows is not None:
        if not active_rows:
            return (
                "import pytest\n\n\n"
                '@pytest.mark.skip(reason="All dataset rows are disabled")\n'
                f"def test_{slug}():\n    pass\n"
            )
        keys = [
            k
            for k in (dataset_schema or list(active_rows[0].keys()))
            if not k.startswith("__") and k not in ("id", "name", "enabled")
        ]
        if keys:
            argnames = ", ".join(keys)
            param_values = []
            for r in active_rows:
                r_vals = (r.get("values") if isinstance(r.get("values"), dict) else r) or {}
                vals = [r_vals.get(k) for k in keys]
                param_values.append(tuple(vals) if len(keys) > 1 else vals[0])
            lines.append(f'@pytest.mark.parametrize("{argnames}", {param_values!r})')
            lines.append(f"def test_{slug}({argnames}):")
        else:
            lines.append(f"def test_{slug}():")
    else:
        lines.append(f"def test_{slug}():")
    lines.extend(
        [
            f'    """{case.name} ({case.public_id})"""',
            "    driver = webdriver.Chrome()",
            "    try:",
        ]
    )
    for step in steps:
        lines.append(f"        # {step.action}")
        if step.expected:
            lines.append(f"        # Expected: {step.expected}")
        if step.code:
            for code_line in step.code.splitlines():
                lines.append(f"        {code_line}")
        else:
            lines.append("        # TODO: no code defined for this step")
        lines.append("")
    lines.append("    finally:")
    lines.append("        driver.quit()")
    return "\n".join(lines) + "\n"
