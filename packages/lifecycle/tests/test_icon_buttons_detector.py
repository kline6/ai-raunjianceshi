from __future__ import annotations

from divine_lifecycle.blackbox.detector import classify_button_intent
from divine_lifecycle.blackbox.models import ElementInfo
from divine_lifecycle.blackbox.selector import _accessible_name, describe


def test_icon_only_button_accessible_name() -> None:
    el_tooltip = ElementInfo(
        tag="button",
        tooltip="点击修改许可数据",
        is_icon_only=True,
    )
    assert _accessible_name(el_tooltip) == "点击修改许可数据"
    assert describe(el_tooltip) == "点击修改许可数据"

    el_icon = ElementInfo(
        tag="button",
        icon_hint="[icon:search]",
        is_icon_only=True,
    )
    assert _accessible_name(el_icon) == ""
    assert describe(el_icon) == "[icon:search]"


def test_classify_button_intent() -> None:
    # 1. 搜索
    btn_search = ElementInfo(tag="button", icon_hint="[icon:search]")
    assert classify_button_intent(btn_search) == "SEARCH"

    # 2. 查找弹窗
    btn_lookup = ElementInfo(tag="button", icon_hint="[lookup:kode_kbli]")
    assert classify_button_intent(btn_lookup) == "LOOKUP_MODAL"

    # 3. 编辑
    btn_edit = ElementInfo(tag="button", tooltip="修改申请人数据", icon_hint="[icon:pencil]")
    assert classify_button_intent(btn_edit) == "EDIT"

    # 4. 创建 / 新增
    btn_add = ElementInfo(tag="button", icon_hint="[icon:plus]")
    assert classify_button_intent(btn_add) == "CREATE"

    # 5. 删除 / 危险操作
    btn_del = ElementInfo(tag="button", text="删除附件")
    assert classify_button_intent(btn_del) == "DELETE"

    # 6. 上传
    btn_upload = ElementInfo(tag="button", tooltip="上传 PDF 文档", icon_hint="[icon:upload]")
    assert classify_button_intent(btn_upload) == "UPLOAD"

    # 7. 日历
    btn_cal = ElementInfo(tag="button", icon_hint="[icon:calendar]")
    assert classify_button_intent(btn_cal) == "CALENDAR"

    # 8. 提交
    btn_sub = ElementInfo(tag="button", text="提交申请")
    assert classify_button_intent(btn_sub) == "SUBMIT"
