"""代码导出服务的单元测试 —— 不需要数据库。
这些测试直接锻炼代码生成逻辑，不涉及任何HTTP或ORM机制。所有输入都是普通的内存ORM实例（没有会话，没有提交）。涵盖了所有三种框架，TODO渲染无代码步骤的路径，`UnsupportedTargetError`路径以及`export_filename`。
"""

from __future__ import annotations

import uuid

import pytest
from divine_api.services.code_export_service import (
    UnsupportedTargetError,
    export_filename,
    generate_export,
)
from divine_db.models.case import TestCase, TestStep
from divine_db.models.code_export import CodeExport
from divine_shared.domain.enums import CaseSource, TargetKind

# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------


def _case(name: str = "Login flow", public_id: str = "TC-1") -> TestCase:
    return TestCase(
        id="case_001",
        suite_id="suite_001",
        public_id=public_id,
        name=name,
        source=CaseSource.MANUAL,
    )


def _step(
    order: int,
    action: str,
    expected: str = "ok",
    code: str | None = None,
) -> TestStep:
    return TestStep(
        id=f"step_{order:03d}",
        case_id="case_001",
        order=order,
        action=action,
        expected=expected,
        code=code,
        mcp_provider="playwright-mcp",
        target_kind=TargetKind.FE_WEB,
    )


# ---------------------------------------------------------------------------
# generate_export — playwright
# ---------------------------------------------------------------------------


def test_playwright_scaffold() -> None:
    case = _case()
    steps = [
        _step(0, "Open /login", code="await page.goto('/login');"),
        _step(1, "Click submit", code="await page.click('#submit');"),
    ]
    row = generate_export(case, steps, "playwright")
    assert isinstance(row, CodeExport)
    assert row.case_id == "case_001"
    assert row.target == "playwright"
    text = row.exported_code_text
    assert "import { test, expect } from '@playwright/test';" in text
    assert "Login flow" in text
    assert "await page.goto('/login');" in text
    assert "await page.click('#submit');" in text
    assert "// Open /login" in text


def test_playwright_multiline_code() -> None:
    case = _case()
    steps = [_step(0, "Fill form", code="await page.fill('#u', 'a');\nawait page.fill('#p', 'b');")]
    row = generate_export(case, steps, "playwright")
    assert "await page.fill('#u', 'a');" in row.exported_code_text
    assert "await page.fill('#p', 'b');" in row.exported_code_text


def test_playwright_no_code_step_renders_todo() -> None:
    case = _case()
    steps = [_step(0, "Unimplemented step", code=None)]
    row = generate_export(case, steps, "playwright")
    assert "TODO: no code defined for this step" in row.exported_code_text


def test_playwright_expected_rendered_as_comment() -> None:
    case = _case()
    steps = [_step(0, "Do X", expected="Y should happen", code="await page.click('#x');")]
    row = generate_export(case, steps, "playwright")
    assert "// Expected: Y should happen" in row.exported_code_text


# ---------------------------------------------------------------------------
# generate_export — cypress
# ---------------------------------------------------------------------------


def test_cypress_scaffold() -> None:
    case = _case()
    steps = [_step(0, "Navigate", code="cy.visit('/login');")]
    row = generate_export(case, steps, "cypress")
    text = row.exported_code_text
    assert "describe(" in text
    assert "Login flow" in text
    assert "it(" in text
    assert "cy.visit('/login');" in text
    assert row.target == "cypress"


def test_cypress_no_code_step_renders_todo() -> None:
    case = _case()
    steps = [_step(0, "Placeholder", code=None)]
    row = generate_export(case, steps, "cypress")
    assert "TODO: no code defined for this step" in row.exported_code_text


# ---------------------------------------------------------------------------
# generate_export — selenium
# ---------------------------------------------------------------------------


def test_selenium_scaffold() -> None:
    case = _case()
    steps = [_step(0, "Navigate to login", code="driver.get('/login')")]
    row = generate_export(case, steps, "selenium")
    text = row.exported_code_text
    assert "def test_" in text
    assert "webdriver.Chrome()" in text
    assert "driver.quit()" in text
    assert "driver.get('/login')" in text
    assert row.target == "selenium"


def test_selenium_name_slugified() -> None:
    case = _case(name="Login & Register Flow!")
    steps = [_step(0, "Do it", code="pass")]
    row = generate_export(case, steps, "selenium")
    assert "def test_login_register_flow" in row.exported_code_text


def test_selenium_no_code_step_renders_todo() -> None:
    case = _case()
    steps = [_step(0, "Unimplemented", code=None)]
    row = generate_export(case, steps, "selenium")
    assert "TODO: no code defined for this step" in row.exported_code_text


# ---------------------------------------------------------------------------
# generate_export — user_id 传播
# ---------------------------------------------------------------------------


def test_generate_export_stores_user_id() -> None:
    uid = uuid.uuid4()
    case = _case()
    steps = [_step(0, "A", code="x")]
    row = generate_export(case, steps, "playwright", user_id=uid)
    assert row.user_id == uid


def test_generate_export_null_user_id_by_default() -> None:
    case = _case()
    steps = [_step(0, "A", code="x")]
    row = generate_export(case, steps, "playwright")
    assert row.user_id is None


# ---------------------------------------------------------------------------
# generate_export — 不支持的目标
# ---------------------------------------------------------------------------


def test_unsupported_target_raises() -> None:
    case = _case()
    steps = [_step(0, "A", code="x")]
    with pytest.raises(UnsupportedTargetError) as exc_info:
        generate_export(case, steps, "jest")
    assert exc_info.value.target == "jest"


# ---------------------------------------------------------------------------
# export_filename
# ---------------------------------------------------------------------------


def test_export_filename_playwright() -> None:
    case = _case(public_id="TC-99")
    assert export_filename(case, "playwright") == "TC-99.spec.ts"


def test_export_filename_cypress() -> None:
    case = _case(public_id="TC-100")
    assert export_filename(case, "cypress") == "TC-100.cy.js"


def test_export_filename_selenium() -> None:
    case = _case(public_id="TC-101")
    assert export_filename(case, "selenium") == "TC-101.py"


def test_export_filename_unknown_falls_back_to_txt() -> None:
    case = _case(public_id="TC-102")
    assert export_filename(case, "unknown") == "TC-102.txt"


# ---------------------------------------------------------------------------
# Data-Driven Testing (DDT) 参数化导出
# ---------------------------------------------------------------------------


def test_selenium_ddt_parametrize() -> None:
    case = _case(name="Role Matrix Login", public_id="TC-DDT-1")
    case.dataset_schema = ["username", "role"]
    case.dataset_rows = [
        {"username": "2213858962@qq.com", "role": "admin", "__enabled": True},
        {"username": "2213858962@qq.com", "role": "staff", "__enabled": True},
    ]
    steps = [_step(0, "Login as role", code="driver.find_element(By.ID, 'u').send_keys(username)")]
    row = generate_export(case, steps, "selenium")
    text = row.exported_code_text

    assert '@pytest.mark.parametrize("username, role"' in text
    assert "('2213858962@qq.com', 'admin')" in text
    assert "('2213858962@qq.com', 'staff')" in text
    assert "def test_role_matrix_login(username, role):" in text
    assert "driver.find_element(By.ID, 'u').send_keys(username)" in text


def test_playwright_ddt_dataset_loop() -> None:
    case = _case(name="Multi Tenant Navigation", public_id="TC-DDT-2")
    case.dataset_schema = ["tenant_url"]
    case.dataset_rows = [
        {"tenant_url": "https://tenant1.dev", "__enabled": True},
        {"tenant_url": "https://tenant2.dev", "__enabled": True},
    ]
    steps = [_step(0, "Navigate", code="await page.goto(data.tenant_url);")]
    row = generate_export(case, steps, "playwright")
    text = row.exported_code_text

    assert "const dataset = [" in text
    assert '"tenant_url": "https://tenant1.dev"' in text
    assert "dataset.forEach((data, index) => {" in text
    assert "Multi Tenant Navigation [row ${index + 1}]" in text
    assert "await page.goto(data.tenant_url);" in text


@pytest.mark.parametrize(
    ("target", "skip_marker"),
    [("playwright", "test.skip("), ("cypress", "it.skip("), ("selenium", "@pytest.mark.skip(")],
)
def test_export_all_disabled_rows_are_skipped(target: str, skip_marker: str) -> None:
    case = _case(name="GDP 2024")
    case.dataset_schema = ["revision"]
    case.dataset_rows = [
        {"enabled": False, "values": {"revision": "-1017"}},
        {"__enabled": False, "revision": "legacy-disabled"},
    ]
    step = _step(0, "Compare GDP", code="should_not_execute()")

    text = generate_export(case, [step], target).exported_code_text

    assert skip_marker in text
    assert "All dataset rows are disabled" in text
    assert "should_not_execute" not in text
    assert "-1017" not in text and "legacy-disabled" not in text
    if target == "selenium":
        compile(text, "generated.py", "exec")
        assert "webdriver" not in text


@pytest.mark.parametrize("target", ["playwright", "cypress", "selenium"])
def test_export_mixed_rows_keeps_only_active_data(target: str) -> None:
    case = _case()
    case.dataset_schema = ["revision"]
    case.dataset_rows = [
        {"enabled": False, "values": {"revision": "-1017"}},
        {"__enabled": False, "revision": "legacy-disabled"},
        {"values": {"revision": "-1018"}},
    ]
    text = generate_export(case, [_step(0, "Check", code="check_revision()")], target).exported_code_text

    assert "-1018" in text
    assert "-1017" not in text and "legacy-disabled" not in text
    assert text.count("check_revision()") == 1


@pytest.mark.parametrize("target", ["playwright", "cypress", "selenium"])
def test_export_empty_matrix_remains_a_non_data_driven_case(target: str) -> None:
    case = _case()
    case.dataset_rows = []
    text = generate_export(case, [_step(0, "Check", code="ordinary_case()")], target).exported_code_text

    assert text.count("ordinary_case()") == 1
    assert "skip(" not in text
    assert "forEach" not in text and "parametrize" not in text
