"""语义化智能表单填充器 —— 面向中文业务表单的合规合成值。

用符合校验规则的取值替代随机的 "test" 字符串，覆盖：
- 统一社会信用代码：18 位（含 GB 32100 校验位）
- 纳税人识别号：统一按 18 位社会信用代码形态产出
- 身份证号：18 位（行政区划 110101、出生日期 19900101、校验位正确）
- 手机号：11 位安全样例（13800138000）
- 邮箱：RFC 合规地址（qa+... @example.com）
- 金额 / 数量：正整数
- 日期：ISO 格式 YYYY-MM-DD
- 网址：合法的 HTTP/HTTPS URL
- 邮编：6 位数字
- 公司 / 姓名 / 地址：符合中文语境的真实感取值

关键词匹配同时接受中文字段名与英文 name/id，印尼语词条已整组移除。
"""

from __future__ import annotations

import datetime
import re
from typing import Any

# 统一社会信用代码（GB 32100-2015）：91 企业段 + 110101 行政区划 + 主体标识码
_USCC = "91110101MA1FL7X23F"
# 身份证号：110101（北京市东城区）+ 19900101 + 顺序码 001 + 校验位 5
_ID_CARD = "110101199001010015"
_MOBILE = "13800138000"
_POSTAL = "100101"
_ADDRESS = "北京市东城区东长安街 1 号"
_COMPANY = "某某科技有限公司"
_PERSON = "张伟"
_DESC = "企业自动化测试说明"

_USCC_RE = re.compile(
    r"(?:统一社会信用代码|社会信用代码|信用代码|统一代码|uscc)"
    r"|\b(?:unified\s+social\s+credit\s+code|social\s+credit\s+code|credit\s*code)\b",
    re.I,
)
_TAX_RE = re.compile(
    r"(?:纳税人识别号|纳税人识别码|纳税人编码|税号|纳税号)"
    r"|\b(?:tax\s*id|taxpayer\s*id|tin)\b",
    re.I,
)
_ID_RE = re.compile(
    r"(?:身份证号码|身份证号|身份证|证件号码|证件号)"
    r"|\b(?:id\s*card|identity\s*card|id\s*number|resident\s*id)\b",
    re.I,
)
_PHONE_RE = re.compile(
    r"(?:手机号码|手机号|手机|联系电话|电话|联系方式)"
    r"|\b(?:phone|tel|telephone|mobile|cellphone|whatsapp|handphone)\b",
    re.I,
)
_EMAIL_RE = re.compile(
    r"(?:电子邮箱|电子邮件|邮箱)"
    r"|\b(?:e-?mail|mail\s*address)\b",
    re.I,
)
_NOMINAL_RE = re.compile(
    r"(?:金额|价格|单价|总价|费用|预算|工资|薪酬|合同金额|金额合计)"
    r"|\b(?:nominal|amount|price|cost|salary|budget|total|value)\b",
    re.I,
)
_NUMBER_RE = re.compile(
    r"(?:数量|个数|件数|台数)"
    r"|\b(?:qty|quantity|count|units?)\b",
    re.I,
)
_DATE_RE = re.compile(
    r"(?:出生日期|日期|时间|生日)"
    r"|\b(?:date|birth|dob|schedule)\b",
    re.I,
)
_URL_RE = re.compile(
    r"(?:网址|网站|链接)"
    r"|\b(?:url|website|link)\b",
    re.I,
)
_POSTAL_RE = re.compile(
    r"(?:邮政编码|邮编)"
    r"|\b(?:zip|postal|postal\s*code)\b",
    re.I,
)
_ADDRESS_RE = re.compile(
    r"(?:详细地址|通讯地址|居住地址|地址|住址|所在地)"
    r"|\b(?:address|location)\b",
    re.I,
)
_COMPANY_RE = re.compile(
    r"(?:公司名称|公司|企业名称|企业|单位名称|单位|集团)"
    r"|\b(?:company|corp|corporation|organization|organisation|org|ltd)\b",
    re.I,
)
_NAME_RE = re.compile(
    r"(?:联系人姓名|联系人|收件人|姓名|名字)"
    r"|\b(?:full\s*name|fullname|name|contact\s*person)\b",
    re.I,
)
_DESC_RE = re.compile(
    r"(?:备注|说明|附言|描述|留言|原因|消息)"
    r"|\b(?:notes?|description|desc|remark|message|reason)\b",
    re.I,
)


def synthesize_semantic_value(
    kind: str = "input",
    label: str = "",
    name: str = "",
    placeholder: str = "",
) -> str:
    """为表单输入元素合成一个符合校验规则、语义可信的取值。"""
    k = (kind or "").lower()
    combined = re.sub(r"[-_]+", " ", f"{name or ''} {label or ''} {placeholder or ''}").lower()

    if _USCC_RE.search(combined):
        return _USCC
    if _TAX_RE.search(combined):
        return _USCC
    if _ID_RE.search(combined):
        return _ID_CARD
    if k == "email" or _EMAIL_RE.search(combined):
        return "qa+automation@example.com"
    if k in {"tel", "phone"} or _PHONE_RE.search(combined):
        return _MOBILE
    if _NOMINAL_RE.search(combined):
        return "100000"
    if _POSTAL_RE.search(combined):
        return _POSTAL
    if k == "number" or _NUMBER_RE.search(combined):
        return "1"
    if k == "date" or _DATE_RE.search(combined):
        return datetime.date.today().isoformat()
    if k == "url" or _URL_RE.search(combined):
        return "https://example.com"
    if _ADDRESS_RE.search(combined):
        return _ADDRESS
    if _COMPANY_RE.search(combined):
        return _COMPANY
    if _NAME_RE.search(combined):
        return _PERSON
    if k == "textarea" or _DESC_RE.search(combined):
        return _DESC

    return "测试取值"


def synthesize_for_element(el: Any) -> str:
    """按 ElementInfo 或同类鸭子类型对象的属性合成表单取值。"""
    kind = getattr(el, "input_type", "") or getattr(el, "kind", "input")
    label = getattr(el, "label", "") or getattr(el, "aria_label", "")
    name = getattr(el, "name", "")
    placeholder = getattr(el, "placeholder", "")
    return synthesize_semantic_value(
        kind=kind,
        label=label,
        name=name,
        placeholder=placeholder,
    )
