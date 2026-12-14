from __future__ import annotations

import datetime
import re

import pytest

from divine_lifecycle.blackbox.models import ElementInfo
from divine_lifecycle.blackbox.semantic_filler import (
    synthesize_for_element,
    synthesize_semantic_value,
)

_USCC_ALPHABET = "0123456789ABCDEFGHJKLMNPQRTUWXY"
_USCC_WEIGHTS = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28]
_ID_WEIGHTS = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
_ID_CHECK = "10X98765432"


def _uscc_checksum_ok(code: str) -> bool:
    if len(code) != 18 or any(ch not in _USCC_ALPHABET for ch in code):
        return False
    total = sum(_USCC_ALPHABET.index(ch) * w for ch, w in zip(code[:17], _USCC_WEIGHTS))
    return _USCC_ALPHABET[(31 - total % 31) % 31] == code[17]


def _id_checksum_ok(code: str) -> bool:
    if len(code) != 18 or not code[:17].isdigit():
        return False
    total = sum(int(ch) * w for ch, w in zip(code[:17], _ID_WEIGHTS))
    return _ID_CHECK[total % 11] == code[17]


def test_synthesize_uscc() -> None:
    val = synthesize_semantic_value(name="uscc", label="统一社会信用代码")
    assert len(val) == 18
    assert val.startswith("91")
    assert re.fullmatch(r"[0-9A-HJ-NPQRTUWXY]{18}", val)
    assert _uscc_checksum_ok(val)


def test_synthesize_tax_id() -> None:
    val = synthesize_semantic_value(label="纳税人识别号")
    assert len(val) == 18
    assert _uscc_checksum_ok(val)


def test_synthesize_id_card() -> None:
    val = synthesize_semantic_value(placeholder="请输入 18 位身份证号码")
    assert len(val) == 18
    assert val[:6] == "110101"
    assert val[6:14] == "19900101"
    assert _id_checksum_ok(val)


def test_synthesize_phone() -> None:
    val = synthesize_semantic_value(kind="tel", label="联系电话 / 手机号")
    assert val == "13800138000"
    assert len(val) == 11
    assert val.isdigit()


def test_synthesize_email() -> None:
    val = synthesize_semantic_value(kind="email")
    assert "@" in val
    assert val.endswith(".com")


def test_synthesize_nominal() -> None:
    val = synthesize_semantic_value(label="合同金额 / 费用")
    assert int(val) > 0


def test_synthesize_date() -> None:
    val = synthesize_semantic_value(kind="date")
    assert val == datetime.date.today().isoformat()


def test_synthesize_element_adapter() -> None:
    el_uscc = ElementInfo(tag="input", name="uscc_code", placeholder="请输入 18 位统一社会信用代码")
    assert synthesize_for_element(el_uscc) == "91110101MA1FL7X23F"

    el_company = ElementInfo(tag="input", label="公司名称 / 申请单位")
    assert "有限公司" in synthesize_for_element(el_company)


def test_synthesize_snake_case_and_postal_code() -> None:
    # 蛇形 name 归一化为空格后仍能命中中文/英文关键词
    val_name = synthesize_semantic_value(name="user_first_name")
    assert val_name == "张伟"

    val_company = synthesize_semantic_value(name="company_name")
    assert "有限公司" in val_company

    # 邮编优先于通用数字 "1"
    val_postal = synthesize_semantic_value(kind="number", name="postal_code", placeholder="邮政编码")
    assert val_postal == "100101"


def test_synthesize_textarea_notes() -> None:
    assert synthesize_semantic_value(kind="textarea") == "企业自动化测试说明"
    assert synthesize_semantic_value(label="备注") == "企业自动化测试说明"


@pytest.mark.parametrize(
    "legacy_label",
    ["Nomor Induk Berusaha", "NPWP Perusahaan", "Nomor KTP / NIK", "Nama PT / Perusahaan"],
)
def test_indonesian_keywords_no_longer_match(legacy_label: str) -> None:
    val = synthesize_semantic_value(label=legacy_label)
    assert val == "测试取值"
