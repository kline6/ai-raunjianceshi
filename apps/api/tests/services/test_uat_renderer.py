"""渲染器冒烟测试 —— PDF 有效、zh/en 两套标签、证据图嵌入（无 DB）。"""

from __future__ import annotations

import base64

import pytest
from divine_api.services.uat_document import UatDocument, UatRow, UatSection
from divine_api.services.uat_renderer import _LABELS, _find_cjk_font, render_pdf

# 1x1 透明 PNG —— 证据列用的最小合法图片。
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _doc(*, locale: str = "zh", evidence: list[str] | None = None) -> UatDocument:
    return UatDocument(
        title="登录模块验收 2026 年 6 月",
        generated_at="2026-06-29 12:00 UTC",
        locale=locale,  # type: ignore[arg-type]
        pass_pct=100,
        sections=[
            UatSection(
                module_name="登录",
                rows=[
                    UatRow(
                        no=1,
                        modul_fitur="登录表单",
                        test_case="校验合法账号可以登录",
                        steps=["输入用户名", "点击登录"],
                        expected=["", "跳转到工作台"],
                        results=["通过", "通过"],
                        status="PASSED",
                        evidence=evidence or [],
                    )
                ],
            )
        ],
    )


def test_render_pdf_is_valid_pdf() -> None:
    pdf = render_pdf(_doc())
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 1000


def test_render_pdf_embeds_evidence_image() -> None:
    uri = "data:image/png;base64," + base64.b64encode(_PNG).decode("ascii")
    pdf = render_pdf(_doc(evidence=[uri]))
    assert pdf[:5] == b"%PDF-"


def test_both_locales_render_and_differ() -> None:
    zh_pdf = render_pdf(_doc(locale="zh"))
    en_pdf = render_pdf(_doc(locale="en"))
    assert zh_pdf[:5] == b"%PDF-" and en_pdf[:5] == b"%PDF-"
    # 不同的标题/标签 → 不同的内容流。
    assert zh_pdf != en_pdf


def test_label_sets_cover_the_same_keys() -> None:
    assert set(_LABELS["zh"]) == set(_LABELS["en"])


def test_zh_labels_are_simplified_chinese() -> None:
    zh = _LABELS["zh"]
    assert zh["doc_title"] == "用户验收测试（UAT）报告"
    assert zh["results_title"] == "测试结果明细"
    assert zh["prepared"] == "编制人"
    # 页脚模板必须仍然带两个 %s（页码/总页数）。
    assert zh["page"].count("%s") == 2
    # 一行都没保留印尼语标签。
    assert not any("Persentase" in value or "Diperiksa" in value for value in zh.values())


def test_unknown_locale_falls_back_to_zh() -> None:
    doc = _doc()
    doc.locale = "xx"  # type: ignore[assignment]
    pdf = render_pdf(doc)
    assert pdf[:5] == b"%PDF-"


def test_zh_pdf_does_not_use_the_core_helvetica_face() -> None:
    """有 CJK 字体时必须嵌字体；没有字体时中文会被转写成 "?"（见下一个测试）。"""
    if _find_cjk_font() is None:
        pytest.skip("本机没有可用的 CJK 字体，走 Helvetica 降级链")
    pdf = render_pdf(_doc())
    assert b"/BaseFont /Helvetica" not in pdf


def test_missing_cjk_font_degrades_without_crashing(monkeypatch: pytest.MonkeyPatch) -> None:
    """一个候选字体都没有时，导出仍必须成功（中文退化为 "?"，不是 500）。"""
    monkeypatch.setattr("divine_api.services.uat_renderer._find_cjk_font", lambda: None)
    pdf = render_pdf(_doc())
    assert pdf[:5] == b"%PDF-"
    assert b"/BaseFont /Helvetica" in pdf


def test_typographic_characters_do_not_crash() -> None:
    # Helvetica 是 Latin-1 核心字体；破折号/引号曾在中途抛出、
    # 最终以裸 500 呈现在导出接口上。
    doc = _doc()
    doc.title = "RDB V43 \u2014 \u201cgrid\u201d selection\u2026"
    doc.sections[0].module_name = "Editor \u2014 caret"
    doc.sections[0].rows[0].test_case = "校验用户不能 \u2192 切换"
    doc.sections[0].rows[0].steps = ["点击 \u2018复制\u2019", "按下 \U0001f600"]
    pdf = render_pdf(doc)
    assert pdf[:5] == b"%PDF-"


def test_bad_evidence_uri_does_not_crash() -> None:
    pdf = render_pdf(_doc(evidence=["data:image/png;base64,not-valid-b64!!"]))
    assert pdf[:5] == b"%PDF-"


def test_undecodable_evidence_image_does_not_crash() -> None:
    # 合法 base64 但图片不可读 —— 截断的截图。Pillow 曾经在 pdf.output() 里
    # 抛出，远在 _first_image 放行之后。
    uri = "data:image/png;base64," + base64.b64encode(_PNG[:20]).decode("ascii")
    assert render_pdf(_doc(evidence=[uri]))[:5] == b"%PDF-"


def _page_count(pdf: bytes) -> int:
    """读页面树 /Count —— 抗压缩的结构断言。"""
    marker = pdf.rindex(b"/Count ") + len(b"/Count ")
    digits = bytes(c for c in pdf[marker : marker + 8] if 48 <= c <= 57)
    return int(digits)


def test_document_has_cover_summary_results_and_signoff() -> None:
    # 封面 + 概要 + 明细 + 签署：一页结论式文档属于回归。
    assert _page_count(render_pdf(_doc())) >= 4

# ruff: noqa: RUF001, RUF002, RUF003 -- 断言里带全角标点，属被测内容
