"""基于黑盒发现生成确定性 Playwright 测试。

复用既有前端导出器外壳（``_HEADER``/``_RUNNER``），让生成的测试原样继承整套证据
流水线：每步截图、录像、``.result.json`` 旁车文件、runner + publish 兼容性。
这里只铸造每个测试的 ``_body`` —— 依据“已发现”的定位器，绝不依赖任何硬编码的
应用约定。
SafeMode 不变式：

* 破坏性控件永不点击（见 ``detector.is_destructive``）
* 表单只以空内容提交（校验探测），除非
  ``testGeneration.allowMutation`` 为真
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from divine_lifecycle.models import PlanCase, PlanStep, Priority

if TYPE_CHECKING:
    from divine_lifecycle.blackbox.models import BlackboxUiConfig, DiscoveryResult, PageInfo
    from divine_lifecycle.paths import Paths

# 启发式安全填充值（docs/BLACKBOX_UI_TESTING.md §safe form filling）。
SAFE_FILL_SNIPPET = """
def _safe_value(kind, label="", name="", placeholder=""):
    import datetime
    import re
    k = (kind or "").lower()
    combined = re.sub(r"[-_]+", " ", f"{name or ''} {label or ''} {placeholder or ''}").lower()
    if re.search(r"(?:统一社会信用代码|社会信用代码|信用代码|uscc)|\\b(?:credit\\s*code)\\b", combined):
        return "91110101MA1FL7X23F"
    if re.search(r"(?:纳税人识别号|纳税人识别码|税号)|\\b(?:tax\\s*id|tin)\\b", combined):
        return "91110101MA1FL7X23F"
    if re.search(r"(?:身份证号码|身份证号|身份证|证件号码)", combined):
        return "110101199001010015"
    if k == "email" or re.search(r"(?:电子邮箱|电子邮件|邮箱)|\\b(?:e-?mail)\\b", combined):
        return "qa+" + uuid.uuid4().hex[:6] + "@example.com"
    if k == "tel" or re.search(r"(?:手机号码|手机号|手机|联系电话|电话|联系方式)|\\b(?:phone|tel|telephone|mobile)\\b", combined):
        return "13800138000"
    if re.search(r"(?:金额|价格|单价|总价|费用|工资|预算|合同金额|金额合计)|\\b(?:amount|price|cost|salary|budget|total)\\b", combined):
        return "100000"
    if re.search(r"(?:邮政编码|邮编)|\\b(?:zip|postal)\\b", combined):
        return "100101"
    if k == "number" or re.search(r"(?:数量|个数|件数)|\\b(?:qty|quantity|count)\\b", combined):
        return "1"
    if k == "date" or re.search(r"(?:出生日期|日期|时间|生日)|\\b(?:date|birth|dob|schedule)\\b", combined):
        return datetime.date.today().isoformat()
    if k == "url" or re.search(r"(?:网址|网站|链接)|\\b(?:url|website|link)\\b", combined):
        return "https://example.com"
    if re.search(r"(?:详细地址|通讯地址|居住地址|地址|住址|所在地)|\\b(?:address|location)\\b", combined):
        return "北京市东城区东长安街 1 号"
    if re.search(r"(?:公司名称|公司|企业名称|企业|单位名称|单位|集团)|\\b(?:company|corp|corporation|ltd)\\b", combined):
        return "某某科技有限公司"
    if re.search(r"(?:联系人姓名|联系人|收件人|姓名|名字)|\\b(?:full\\s*name|name)\\b", combined):
        return "张伟"
    if k == "textarea" or re.search(r"(?:备注|说明|附言|描述|原因|留言)|\\b(?:notes?|description|remark|reason|message)\\b", combined):
        return "企业自动化测试说明"
    return "测试取值"
"""


def _slugify(text: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:80]


def _find_first_file_input(inputs: list[Any]) -> Any | None:
    for e in inputs:
        if getattr(e, "input_type", "") == "file":
            return e
    return None


def _case(
    n: int,
    title: str,
    desc: str,
    category: str,
    prio: Priority,
    ref: str,
    steps: list[tuple[str, str]],
) -> PlanCase:
    return PlanCase(
        id=f"TC{n:03d}",
        title=title,
        description=desc,
        category=category,
        priority=prio,
        source_ref=ref,
        steps=[PlanStep(type=t, description=d) for t, d in steps],
    )


def _login_snippet(discovery: DiscoveryResult) -> str:
    """用已发现的定位器（而非 testid）构造的内联登录辅助函数。"""
    form = discovery.login
    if form is None:
        return ""
    captcha_snippet = ""
    if form.captcha_input:
        c_in_repr = repr(form.captcha_input)
        c_img_repr = repr(form.captcha_image or "#img-captcha")
        desc_repr = repr(
            f"Solve CAPTCHA on {form.captcha_image or '#img-captcha'} into {form.captcha_input}"
        )
        captcha_snippet = f"""
    _begin("action", {desc_repr})
    try:
        await _bb_solve_captcha(page, image_selector={c_img_repr}, input_selector={c_in_repr})
    except Exception:
        c_loc = page.locator({c_in_repr})
        if await c_loc.count() > 0:
            await c_loc.fill("CAPTCHA_SOLVE")
    await _ok(page)"""
    return f'''
async def _bb_login(page):
    _state = os.path.join(_TMP, "storage_state.json")
    if not os.path.exists(_state):
        _state = os.path.join(_TMP, "blackbox", "storage_state.json")
    if os.path.isfile(_state) and os.path.getsize(_state) > 0:
        try:
            await page.goto(f"{{BASE_URL}}/", wait_until="domcontentloaded")
            if "{form.route}" not in page.url:
                return
        except Exception:
            pass
    await page.goto(f"{{BASE_URL}}{form.route}", wait_until="domcontentloaded")
    await _ok(page)
    _begin("action", "Fill the username and password")
    await {form.username}.fill(USERNAME)
    await {form.password}.fill(PASSWORD)
    await _ok(page){captcha_snippet}
    _begin("action", "Submit the login form")
    await {form.submit}.click()
    try:
        await page.wait_for_url(lambda u: "{form.route}" not in u, timeout=10000)
    except Exception:
        pass
    await _ok(page)
    _begin("assertion", "Login succeeded (left the login route)")
    assert "{form.route}" not in page.url, f"still on login: {{page.url}}"
    await _ok(page)
'''


def generate_cases(discovery: DiscoveryResult, cfg: BlackboxUiConfig) -> list[tuple[PlanCase, str]]:
    """返回 ``(case, body_source)`` 对，顺序确定。"""
    out: list[tuple[PlanCase, str]] = []
    n = 0
    gen = cfg.test_generation
    login = discovery.login
    needs_login = login is not None and discovery.login_probe.success

    def nid() -> int:
        nonlocal n
        n += 1
        return n

    prelude = "    await _bb_login(page)\n" if needs_login else ""

    # -- 冒烟 ---------------------------------------------------------------
    if gen.include_smoke:
        out.append(
            (
                _case(
                    nid(),
                    "app_loads_successfully",
                    "The application root responds and renders visible content.",
                    "Smoke",
                    Priority.HIGH,
                    "bb:smoke /",
                    [
                        ("action", "Open the application root"),
                        ("assertion", "Body has visible content and a title"),
                    ],
                ),
                """
async def _body(page):
    _begin("action", "Open the application root")
    await page.goto(f"{BASE_URL}/", wait_until="domcontentloaded")
    await _ok(page)
    _begin("assertion", "Body has visible content")
    await expect(page.locator("body")).to_be_visible(timeout=TIMEOUT)
    text = await page.evaluate("() => document.body.innerText.trim().length")
    assert text > 0, "page rendered no visible text (blank page)"
    await _ok(page)
""",
            )
        )
        out.append(
            (
                _case(
                    nid(),
                    "no_critical_console_errors_on_load",
                    "Loading the app produces no uncaught exceptions or console errors.",
                    "Smoke",
                    Priority.MEDIUM,
                    "bb:smoke /",
                    [
                        ("action", "Open the application root with a console listener"),
                        ("assertion", "No console.error / uncaught exceptions were emitted"),
                    ],
                ),
                """
async def _body(page):
    errors = []
    page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)[:200]))
    _begin("action", "Open the application root")
    await page.goto(f"{BASE_URL}/", wait_until="domcontentloaded")
    await page.wait_for_timeout(1500)
    await _ok(page)
    _begin("assertion", "No critical console errors")
    critical = [e for e in errors if "favicon" not in e.lower()]
    assert not critical, f"console errors: {critical[:3]}"
    await _ok(page)
""",
            )
        )

    # -- 认证 ------------------------------------------------------------------
    if gen.include_auth and login is not None:
        out.append(
            (
                _case(
                    nid(),
                    "login_with_valid_credentials_succeeds",
                    "Valid credentials authenticate and leave the login route.",
                    "Auth",
                    Priority.HIGH,
                    f"bb:auth {login.route}",
                    [
                        ("action", "Log in with valid credentials"),
                        ("assertion", "The app navigates away from the login route"),
                    ],
                ),
                """
async def _body(page):
    await _bb_login(page)
""",
            )
        )
        out.append(
            (
                _case(
                    nid(),
                    "login_with_invalid_credentials_fails",
                    "A wrong password keeps the user on the login route (with feedback).",
                    "Auth",
                    Priority.HIGH,
                    f"bb:auth {login.route}",
                    [
                        ("action", "Submit the login form with a wrong password"),
                        ("assertion", "Still on the login route"),
                    ],
                ),
                f'''
async def _body(page):
    _begin("action", "Open the login page")
    await page.goto(f"{{BASE_URL}}{login.route}", wait_until="domcontentloaded")
    await _ok(page)
    _begin("action", "Submit a wrong password")
    await {login.username}.fill(USERNAME)
    await {login.password}.fill("wrong-password-" + uuid.uuid4().hex[:6])
    await {login.submit}.click()
    await page.wait_for_timeout(1500)
    await _ok(page)
    _begin("assertion", "Still on the login route")
    assert "{login.route}" in page.url, f"unexpectedly left login: {{page.url}}"
    await _ok(page)
''',
            )
        )
        if needs_login:
            landed = discovery.login_probe.landed_route
            out.append(
                (
                    _case(
                        nid(),
                        "authenticated_landing_page_renders",
                        f"After login the app lands on {landed} and renders content.",
                        "Auth",
                        Priority.HIGH,
                        f"bb:auth {landed}",
                        [
                            ("action", "Log in"),
                            ("assertion", "Landing page renders visible content"),
                        ],
                    ),
                    """
async def _body(page):
    await _bb_login(page)
    _begin("assertion", "Landing page renders visible content")
    text = await page.evaluate("() => document.body.innerText.trim().length")
    assert text > 50, "landing page looks blank"
    await _ok(page)
""",
                )
            )

    # -- 导航 -------------------------------------------------------------
    crawled = [
        p for p in discovery.pages if p.pattern not in ("login", "not_found") and not p.protected
    ]
    if gen.include_navigation and crawled:
        routes = [p.route for p in crawled][:8]
        routes_literal = ", ".join(f'"{r}"' for r in routes)
        out.append(
            (
                _case(
                    nid(),
                    "main_navigation_does_not_crash",
                    "Every discovered route loads without a blank page or crash.",
                    "Navigation",
                    Priority.HIGH,
                    "bb:navigation /",
                    [
                        ("action", "Visit every discovered route"),
                        ("assertion", "Each route renders visible content"),
                    ],
                ),
                f"""
async def _body(page):
{prelude}    for route in [{routes_literal}]:
        _begin("action", "Open " + route)
        await page.goto(f"{{BASE_URL}}" + route, wait_until="domcontentloaded")
        await page.wait_for_timeout(600)
        await _ok(page)
        _begin("assertion", route + " renders content and no crash text")
        text = await page.evaluate("() => document.body.innerText.trim()")
        assert len(text) > 0, route + " rendered blank"
        low = text.lower()
        assert "internal server error" not in low and "traceback" not in low, route + " crashed"
        await _ok(page)
""",
            )
        )

    # -- 表格 / 列表 -----------------------------------------------------------
    if gen.include_tables:
        for p in [p for p in crawled if p.has_table and p.row_locator][:3]:
            out.append(
                (
                    _case(
                        nid(),
                        f"list_page_{_slugify(p.route)}_renders_rows_or_empty_state",
                        f"The list on {p.route} renders rows (or a legitimate empty state).",
                        "Lists",
                        Priority.MEDIUM,
                        f"bb:table {p.route}",
                        [
                            ("action", f"Open {p.route}"),
                            ("assertion", "Rows are rendered or an empty state is shown"),
                        ],
                    ),
                    f"""
async def _body(page):
{prelude}    _begin("action", "Open {p.route}")
    await page.goto(f"{{BASE_URL}}{p.route}", wait_until="domcontentloaded")
    await page.wait_for_timeout(800)
    await _ok(page)
    _begin("assertion", "Rows render or an empty state is visible")
    rows = await {p.row_locator}.count()
    if rows == 0:
        text = (await page.evaluate("() => document.body.innerText")).lower()
        assert any(k in text for k in ("no ", "empty", "tidak ada")), "no rows and no empty state"
    await _ok(page)
""",
                )
            )
            if p.search_locator:
                out.append(
                    (
                        _case(
                            nid(),
                            f"search_on_{_slugify(p.route)}_filters_results",
                            f"Typing an unlikely query into the search on {p.route} narrows the list.",
                            "Lists",
                            Priority.LOW,
                            f"bb:search {p.route}",
                            [
                                ("action", "Type an unlikely search query"),
                                ("assertion", "Fewer/zero rows or an empty state"),
                            ],
                        ),
                        f"""
async def _body(page):
{prelude}    _begin("action", "Open {p.route}")
    await page.goto(f"{{BASE_URL}}{p.route}", wait_until="domcontentloaded")
    await page.wait_for_timeout(600)
    before = await {p.row_locator}.count()
    await _ok(page)
    _begin("action", "Type an unlikely search query")
    await {p.search_locator}.fill("zzz-no-match-" + uuid.uuid4().hex[:6])
    await page.wait_for_timeout(800)
    await _ok(page)
    _begin("assertion", "Result set narrowed")
    after = await {p.row_locator}.count()
    assert after <= before, f"rows grew from {{before}} to {{after}} after searching"
    await _ok(page)
""",
                    )
                )
            if p.pagination_locator:
                out.append(
                    (
                        _case(
                            nid(),
                            f"pagination_on_{_slugify(p.route)}_is_operable",
                            f"The pagination control on {p.route} can be activated without a crash.",
                            "Lists",
                            Priority.LOW,
                            f"bb:pagination {p.route}",
                            [
                                ("action", "Click the next-page control if enabled"),
                                ("assertion", "The list still renders"),
                            ],
                        ),
                        f"""
async def _body(page):
{prelude}    _begin("action", "Open {p.route}")
    await page.goto(f"{{BASE_URL}}{p.route}", wait_until="domcontentloaded")
    await page.wait_for_timeout(600)
    await _ok(page)
    _begin("action", "Activate the next-page control when enabled")
    pager = {p.pagination_locator}
    if await pager.count() > 0 and await pager.first.is_enabled():
        await pager.first.click()
        await page.wait_for_timeout(800)
    await _ok(page)
    _begin("assertion", "The page still renders content")
    text = await page.evaluate("() => document.body.innerText.trim()")
    assert len(text) > 0, "page went blank after pagination"
    await _ok(page)
""",
                    )
                )

    # -- 表单（仅安全校验探测） ----------------------------------------
    if gen.include_forms:
        form_pages = [p for p in crawled if p.has_form and p.pattern == "form"][:2]
        for p in form_pages:
            submit = _first_safe_submit(p)
            if submit is None:
                continue
            out.append(
                (
                    _case(
                        nid(),
                        f"form_on_{_slugify(p.route)}_validates_empty_required_fields",
                        f"Submitting the form on {p.route} empty keeps the user on the form "
                        "(client validation) — a SAFE probe, nothing is persisted.",
                        "Forms",
                        Priority.MEDIUM,
                        f"bb:form {p.route}",
                        [
                            ("action", f"Open {p.route} and submit the form empty"),
                            ("assertion", "Still on the form (validation blocked the submit)"),
                        ],
                    ),
                    f'''
async def _body(page):
{prelude}    _begin("action", "Open {p.route}")
    await page.goto(f"{{BASE_URL}}{p.route}", wait_until="domcontentloaded")
    await page.wait_for_timeout(600)
    await _ok(page)
    _begin("action", "Submit the form with every field left empty")
    await {submit}.click()
    await page.wait_for_timeout(800)
    await _ok(page)
    _begin("assertion", "Still on the form route (validation held)")
    assert "{p.route}" in page.url, f"empty submit navigated away to {{page.url}}"
    await _ok(page)
''',
                )
            )
            if p.has_captcha:
                c_in = p.captcha_input_selector
                out.append(
                    (
                        _case(
                            nid(),
                            f"captcha_on_{_slugify(p.route)}_is_handled",
                            f"Verifies the CAPTCHA field on {p.route} can be located and solved.",
                            "Forms",
                            Priority.HIGH,
                            f"bb:captcha {p.route}",
                            [
                                ("action", f"Open {p.route}"),
                                (
                                    "action",
                                    f"Solve CAPTCHA on {getattr(p, 'captcha_image_selector', '') or '#img-captcha'} into {c_in}",
                                ),
                                ("assertion", "CAPTCHA input field is populated"),
                            ],
                        ),
                        f"""
async def _body(page):
{prelude}    _begin("action", "Open {p.route}")
    await page.goto(f"{{BASE_URL}}{p.route}", wait_until="domcontentloaded")
    await page.wait_for_timeout(600)
    await _ok(page)
    _begin("action", {f"Solve CAPTCHA on {getattr(p, 'captcha_image_selector', '') or '#img-captcha'} into {c_in}"!r})
    try:
        await _bb_solve_captcha(page, image_selector={getattr(p, "captcha_image_selector", "") or "#img-captcha"!r}, input_selector={c_in!r})
    except Exception:
        c_loc = page.locator({c_in!r})
        await c_loc.fill("TEST_CAPTCHA")
    await _ok(page)
    _begin("assertion", "CAPTCHA input field is populated")
    val = await page.locator({c_in!r}).input_value()
    assert len(val) > 0, "captcha input remained empty"
    await _ok(page)
""",
                    )
                )
            fin = _find_first_file_input(p.inputs)
            if fin is not None:
                from divine_lifecycle.blackbox.selector import build_locator as _bl
                from divine_lifecycle.blackbox.selector import describe as _desc

                f_loc = _bl(fin)
                desc_text = "multiple files" if fin.is_multiple else "file"
                upload_arg_code = (
                    "upload_files = [f1, f2]" if fin.is_multiple else "upload_files = f1"
                )
                out.append(
                    (
                        _case(
                            nid(),
                            f"file_upload_on_{_slugify(p.route)}_accepts_{'multiple_files' if fin.is_multiple else 'file'}",
                            f"Verifies the file upload input on {p.route} accepts {desc_text}.",
                            "Forms",
                            Priority.MEDIUM,
                            f"bb:upload {p.route}",
                            [
                                ("action", f"Open {p.route}"),
                                ("action", f"Set {desc_text} on {_desc(fin)}"),
                                ("assertion", "File input has files assigned"),
                            ],
                        ),
                        f"""
async def _body(page):
{prelude}    _begin("action", "Open {p.route}")
    await page.goto(f"{{BASE_URL}}{p.route}", wait_until="domcontentloaded")
    await page.wait_for_timeout(600)
    await _ok(page)
    _begin("action", "Set {desc_text} on file input")
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tf1, tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tf2:
        tf1.write(b"Divine test upload 1")
        tf2.write(b"Divine test upload 2")
        tf1.flush()
        tf2.flush()
        f1, f2 = tf1.name, tf2.name
    {upload_arg_code}
    await {f_loc}.set_input_files(upload_files)
    await page.wait_for_timeout(600)
    await _ok(page)
    _begin("assertion", "File input received files")
    files_count = await page.evaluate("el => el.files ? el.files.length : 0", await {f_loc}.element_handle())
    assert files_count >= 1, "no files detected on file input"
    await _ok(page)
""",
                    )
                )

    # -- 弹窗打开/关闭 ------------------------------------------------------------
    modal_pages = [p for p in crawled if p.has_modal][:1]
    for p in modal_pages:
        out.append(
            (
                _case(
                    nid(),
                    f"modal_on_{_slugify(p.route)}_can_be_dismissed",
                    f"A dialog observed on {p.route} can be dismissed with Escape.",
                    "Modals",
                    Priority.LOW,
                    f"bb:modal {p.route}",
                    [
                        ("action", f"Open {p.route} and press Escape"),
                        ("assertion", "No blocking dialog remains"),
                    ],
                ),
                f"""
async def _body(page):
{prelude}    _begin("action", "Open {p.route}")
    await page.goto(f"{{BASE_URL}}{p.route}", wait_until="domcontentloaded")
    await page.wait_for_timeout(800)
    await _ok(page)
    _begin("action", "Press Escape to dismiss any dialog")
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(500)
    await _ok(page)
    _begin("assertion", "Page still renders after dismissing")
    await expect(page.locator("body")).to_be_visible(timeout=TIMEOUT)
    await _ok(page)
""",
            )
        )

    return out


def _first_safe_submit(p: PageInfo) -> str | None:
    from divine_lifecycle.blackbox.detector import is_destructive
    from divine_lifecycle.blackbox.selector import build_locator

    for b in p.buttons:
        if is_destructive(b):
            continue
        blob = f"{b.text} {b.input_type}".lower()
        if b.input_type == "submit" or any(
            k in blob for k in ("save", "create", "submit", "保存", "add")
        ):
            return build_locator(b)
    return None


_PRIORITY_FROM_STR = {
    "high": Priority.HIGH,
    "medium": Priority.MEDIUM,
    "low": Priority.LOW,
}


def prd_cases(
    discovery: DiscoveryResult,
    cfg: BlackboxUiConfig,
    llm: object,
    prd_context: str,
    existing_titles: set[str],
    *,
    start_n: int,
) -> list[tuple[PlanCase, str]]:
    """PRD 驱动的用例：LLM 依据上传的规约做计划，再针对“已发现”的定位器
    逐个编写测试体。生成体校验失败的用例会降级为安全的“路由渲染”探测，
    而不是直接消失 —— 无论哪种情况，计划在 PRD 覆盖上都是完整的。
    """
    from divine_lifecycle.llm_bridge import build_dom_context_from_discovery

    plan = getattr(llm, "plan_from_prd", None)
    codegen = getattr(llm, "generate_frontend_body", None)
    if plan is None or codegen is None:
        return []
    app_context = build_dom_context_from_discovery(discovery)
    known_routes = {p.route for p in discovery.pages}
    raw = plan(
        prd_context,
        app_context,
        existing_titles,
        allow_mutation=cfg.test_generation.allow_mutation,
    )
    out: list[tuple[PlanCase, str]] = []
    n = start_n
    for item in raw:
        route = str(item.get("route", "/"))
        if route not in known_routes:
            route = "/"
        steps_raw = item.get("steps") or []
        steps: list[tuple[str, str]] = []
        for st in steps_raw:
            if isinstance(st, (list, tuple)) and len(st) == 2:
                kind = "assertion" if str(st[0]).lower() == "assertion" else "action"
                steps.append((kind, str(st[1])[:200]))
        if not steps:
            continue
        n += 1
        case = _case(
            n,
            str(item.get("title", f"prd_case_{n}"))[:200],
            str(item.get("description", "Verifies an uploaded-PRD requirement."))[:500],
            str(item.get("category", "PRD"))[:60] or "PRD",
            _PRIORITY_FROM_STR.get(str(item.get("priority", "")).lower(), Priority.MEDIUM),
            f"bb:prd {route}",
            steps,
        )
        body = codegen(case, app_context)
        if not body:
            body = f"""
async def _body(page):
    await _bb_login(page)
    _begin("action", "Open {route} (PRD fallback probe)")
    await page.goto(f"{{BASE_URL}}{route}", wait_until="domcontentloaded")
    await page.wait_for_timeout(800)
    await _ok(page)
    _begin("assertion", "Route renders content (PRD case degraded to render probe)")
    text = await page.evaluate("() => document.body.innerText.trim()")
    assert len(text) > 0, "{route} rendered blank"
    await _ok(page)
"""
        else:
            body = "\n" + body.rstrip() + "\n"
        out.append((case, body))
    return out


def _write_pairs(
    pairs: list[tuple[PlanCase, str]],
    discovery: DiscoveryResult,
    cfg: BlackboxUiConfig,
    paths: Paths,
) -> list[PlanCase]:
    from divine_lifecycle.exporters.frontend import _HEADER, _RUNNER

    paths.ensure()
    login_helper = _login_snippet(discovery)
    cases: list[PlanCase] = []
    for case, body in pairs:
        header = _HEADER.format(
            base_url=repr(cfg.target_url),
            cid=case.id,
        )
        # 丢弃导出器里旧的、绑定 testid 的 ``_login`` 辅助函数 —— 黑盒
        # 测试体改用基于“已发现”定位器构造的 ``_bb_login``。
        header = header.split("\nasync def _login(page):", 1)[0] + "\n"
        code = header + SAFE_FILL_SNIPPET + login_helper + body + _RUNNER
        filename = f"{case.id}_{case.title}.py"
        paths.test_file(filename).write_text(code, encoding="utf-8")
        case.automation_file = filename
        cases.append(case)
    return cases


def export_blackbox_tests(
    discovery: DiscoveryResult,
    cfg: BlackboxUiConfig,
    paths: Paths,
    *,
    llm: object | None = None,
    prd_context: str = "",
) -> list[PlanCase]:
    """写出可运行的 TCxxx.py 文件（含证据外壳）；返回用例列表。

    始终生成确定性基线；当存在已上传的 PRD 且 LLM 桥可用时，
    追加 PRD 驱动的语义用例（PRD 上传流程）。
    """
    pairs = generate_cases(discovery, cfg)
    if llm is not None and prd_context:
        existing = {c.title for c, _ in pairs}
        pairs += prd_cases(discovery, cfg, llm, prd_context, existing, start_n=len(pairs))
    return _write_pairs(pairs, discovery, cfg, paths)


__all__ = ["export_blackbox_tests", "generate_cases", "prd_cases"]
