"""启发式探测器：登录表单 + 页面模式。确定性执行，不使用 LLM。

这里不引用任何应用专属的 ``data-testid`` —— 旧的 divine-example 约定只是一个
输入信号（经由选择器策略的第 1 档），从不是硬性要求。
"""

from __future__ import annotations

import re

from divine_lifecycle.blackbox.models import ElementInfo, LoginForm, PageInfo
from divine_lifecycle.blackbox.selector import build_locator

_USERNAME_HINTS = (
    "email",
    "e-mail",
    "user",
    "login",
    "account",
    "identifier",
    "phone",
    "用户名",
    "账号",
    "手机号",
    "邮箱",
)
_SUBMIT_HINTS = (
    "sign in",
    "log in",
    "login",
    "submit",
    "continue",
    "next",
    "登录",
    "登陆",
    "提交",
    "保存",
)
_REMEMBER_HINTS = ("remember", "keep me", "记住")
_DESTRUCTIVE_HINTS = (
    "delete",
    "remove",
    "destroy",
    "logout",
    "log out",
    "sign out",
    "注销",
    "退出登录",
    "删除",
    "移除",
    "cancel subscription",
    "unsubscribe",
    "payment",
    "pay ",
    "checkout",
    "billing",
    "publish",
    "send",
    "approve",
    "reject",
    "submit final",
    "deactivate",
    "作废",
    "禁用",
    "支付",
    "付款",
    "发布",
    "发送",
    "通过",
    "驳回",
)

_ERROR_TEXT_RE = re.compile(
    r"(something went wrong|internal server error|unexpected error|exception|traceback"
    r"|terjadi kesalahan)",
    re.I,
)
_FORBIDDEN_RE = re.compile(r"(forbidden|unauthorized|access denied|403|401|tidak berhak)", re.I)
_NOT_FOUND_RE = re.compile(r"(not found|404|page (doesn.t|does not) exist|halaman tidak)", re.I)
_EMPTY_RE = re.compile(r"(no \w+ yet|nothing here|empty|no results|no data|tidak ada \w+)", re.I)


def _blob(el: ElementInfo) -> str:
    return " ".join(
        (
            el.testid,
            el.name,
            el.dom_id,
            el.placeholder,
            el.label,
            el.aria_label,
            el.autocomplete,
            el.text,
            el.tooltip,
            el.icon_hint,
        )
    ).lower()


def is_destructive(el: ElementInfo) -> bool:
    """SafeMode 闸门 —— 爬取或生成测试时绝不点击/提交这些控件。"""
    return any(h in _blob(el) for h in _DESTRUCTIVE_HINTS)


def classify_button_intent(el: ElementInfo) -> str:
    """对按钮的用户意图分类，包括纯图标控件。

    返回：'SEARCH'、'LOOKUP_MODAL'、'CREATE'、'EDIT'、'DELETE'、'UPLOAD'、'CALENDAR'、'SUBMIT' 或 'CUSTOM'。
    """
    blob = _blob(el)
    if el.input_type == "submit" or any(
        k in blob
        for k in ("submit", "save", "next", "continue", "提交", "保存", "下一步")
    ):
        return "SUBMIT"
    if is_destructive(el):
        return "DELETE"
    if "lookup" in blob or "modal-trigger" in blob or "modal-toggle" in blob:
        return "LOOKUP_MODAL"
    if any(k in blob for k in ("search", "icon:search", "fa-search", "搜索", "查询")):
        return "SEARCH"
    if any(k in blob for k in ("edit", "icon:pencil", "icon:edit", "编辑", "修改")):
        return "EDIT"
    if any(k in blob for k in ("add", "icon:plus", "new", "create", "新增", "新建", "添加", "创建")):
        return "CREATE"
    if any(k in blob for k in ("upload", "icon:upload", "import", "上传", "导入")):
        return "UPLOAD"
    if any(k in blob for k in ("calendar", "icon:calendar", "date", "日历", "日期", "排期")):
        return "CALENDAR"
    return "CUSTOM"


def detect_login_form(page: PageInfo, *, ignore_testids: bool = False) -> LoginForm:
    """在页面的元素集合中找出用户名/密码/提交（以及“记住我”）。

    不绑定特定属性，DOM 给出的任何线索都用：type、name、autocomplete、label、
    placeholder、aria-label、可见文本。若不存在密码字段则返回空的 LoginForm
    （``.found()`` 为 False）。
    """
    form = LoginForm(route=page.route)

    password = next(
        (e for e in page.inputs if e.input_type == "password" or "password" in _blob(e)),
        None,
    )
    if password is None:
        return form

    username = None
    for e in page.inputs:
        if e is password or e.input_type in ("checkbox", "radio", "hidden", "submit"):
            continue
        blob = _blob(e)
        if e.input_type == "email" or e.autocomplete in ("username", "email"):
            username = e
            break
        if any(h in blob for h in _USERNAME_HINTS):
            username = e
            break
    if username is None:  # 回退到密码框前面那个文本输入框
        text_inputs = [
            e
            for e in page.inputs
            if e is not password and e.input_type in ("", "text", "email", "tel")
        ]
        username = text_inputs[0] if text_inputs else None
    if username is None:
        return form

    submit = None
    for b in page.buttons:
        blob = _blob(b)
        if is_destructive(b):
            continue
        if b.input_type == "submit" or any(h in blob for h in _SUBMIT_HINTS):
            submit = b
            break
    if submit is None and page.buttons:
        submit = page.buttons[0]
    if submit is None:
        return form

    form.username = build_locator(username, ignore_testids=ignore_testids)
    form.password = build_locator(password, ignore_testids=ignore_testids)
    form.submit = build_locator(submit, ignore_testids=ignore_testids)

    remember = next(
        (
            e
            for e in page.inputs
            if e.input_type == "checkbox" and any(h in _blob(e) for h in _REMEMBER_HINTS)
        ),
        None,
    )
    if remember is not None:
        form.remember = build_locator(remember, ignore_testids=ignore_testids)

    error = next((e for e in page.inputs + page.buttons if "error" in _blob(e)), None)
    if error is not None:
        form.error = build_locator(error, ignore_testids=ignore_testids)

    if page.has_captcha and page.captcha_input_selector:
        form.captcha_input = page.captcha_input_selector
        form.captcha_image = page.captcha_image_selector
    else:
        has_c, c_in, c_img, _, _ = detect_captcha_form(page)
        if has_c:
            form.captcha_input = c_in
            form.captcha_image = c_img
    return form


def detect_page_pattern(page: PageInfo) -> str:
    """把爬取到的页面归入 ``PAGE_PATTERNS`` 之一。"""
    text = page.visible_text_sample
    if page.blank:
        return "blank"
    if _NOT_FOUND_RE.search(text) or _NOT_FOUND_RE.search(page.title):
        return "not_found"
    if _FORBIDDEN_RE.search(text):
        return "forbidden"
    if _ERROR_TEXT_RE.search(text):
        return "error"
    if any(e.input_type == "password" for e in page.inputs):
        return "login"
    if page.has_modal:
        return "modal"
    if page.has_table:
        return "list"
    if _EMPTY_RE.search(text):
        return "empty"
    form_inputs = [e for e in page.inputs if e.input_type not in ("checkbox", "radio", "hidden")]
    if len(form_inputs) >= 2 and page.buttons:
        return "form"
    route = page.route.lower()
    if any(k in route for k in ("dashboard", "home", "overview")) or "dashboard" in text.lower():
        return "dashboard"
    if re.search(r"/\d+$|/[0-9a-f-]{8,}$", page.route):
        return "detail"
    return "unknown"


def detect_captcha_form(page: PageInfo) -> tuple[bool, str, str, str, str]:
    """检测页面是否包含验证码输入框 + 图片的配对。

    返回 (has_captcha, input_selector, image_selector, captcha_type, refresh_target)。
    """
    if page.has_captcha and page.captcha_input_selector:
        return (
            True,
            page.captcha_input_selector,
            page.captcha_image_selector,
            page.captcha_type or "auto",
            page.refresh_target or page.captcha_image_selector,
        )

    for el in page.inputs:
        blob = _blob(el)
        if "captcha" in blob or "security_code" in blob or "verify_code" in blob:
            in_sel = (
                f"#{el.dom_id}"
                if el.dom_id
                else (f"input[name='{el.name}']" if el.name else "input")
            )
            if el.frame_selector:
                in_sel = f"{el.frame_selector} >> {in_sel}"
            img_sel = "#img-captcha"
            if el.frame_selector:
                img_sel = f"{el.frame_selector} >> {img_sel}"
            return True, in_sel, img_sel, "auto", img_sel
    return False, "", "", "", ""
