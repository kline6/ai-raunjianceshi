"""用 fpdf2 把 UatDocument 渲染为带品牌标识的 PDF（纯 Python，无需系统库）。

有意选择它而不是 WeasyPrint：导出必须既能跑在 Docker 中，也能跑在
npx 本地分发包中（用户笔记本上的 uvicorn，依赖来自 wheel）。fpdf2 + Pillow 都是
自包含的 wheel；WeasyPrint 需要原生 pango/cairo，裸笔记本上没有。
确定性强、不用 LLM。标签是一个模块内的小型语言字典。

文档结构（签署级，对应 sample-dokumen-uat.pdf 加上
Kline 品牌封面）：

1. 封面      —— 深色品牌页：Divine 标记、引导语、标题、项目、日期。
2. 摘要      —— 文档信息、按状态计数、范围表、状态图例。
3. 结果      —— 每个测试集一节一张深蓝表头的表，白/斑马表体，
                证据列内嵌截图。
4. 签署      —— 编制 / 复核 / 批准 三个签字框。

封面之后的每一页都带页眉和带 ``page N of M`` 的「Powered by Kline"
页脚。
"""

from __future__ import annotations

import base64
import os
from dataclasses import replace
from io import BytesIO
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import TextEmphasis
from fpdf.fonts import FontFace
from PIL import Image

from divine_api.services.uat_document import UatDocument

_NAVY = (31, 58, 95)
_NAVY2 = (51, 80, 122)
_WHITE = (255, 255, 255)
_BLACK = (0, 0, 0)
_INK = (17, 24, 39)
_MUTED = (110, 122, 138)
# 示例文档配色：白色正文，交替行用极浅的蓝色，
# 再配细的蓝灰色线条。深蓝只留给横幅与标题行。
_ZEBRA = (234, 240, 248)
_RULE = (140, 160, 185)
# Kline 品牌（apps/web/public/logo.svg）：近黑底，绿色强调。
_BRAND_BG = (10, 10, 10)
_BRAND_GREEN = (74, 222, 128)
_BRAND_GREEN_DIM = (43, 122, 74)
_BRAND_FG = (240, 240, 240)

_STATUS_COLOR = {"PASSED": (21, 128, 61), "FAILED": (185, 28, 28), "NOT RUN": (161, 98, 7)}
_STATUS_ORDER = ("PASSED", "FAILED", "NOT RUN")

_LABELS: dict[str, dict[str, str]] = {
    "zh": {
        "doc_title": "用户验收测试（UAT）报告",
        "eyebrow": "KLINE - DIVINE",
        "cover_kicker": "测试执行记录",
        "no": "序号",
        "modul": "模块 / 功能",
        "test_case": "测试用例",
        "test_step": "测试步骤",
        "expected": "预期结果",
        "test_result": "实测结果 / 错误",
        "status": "状态",
        "evidence": "证据",
        "result_percent": "通过率",
        "generated": "日期",
        "not_run": "未执行",
        "summary_title": "执行概要",
        "info_title": "文档信息",
        "field": "字段",
        "value": "内容",
        "doc_type": "文档类型",
        "doc_type_value": "用户验收测试报告",
        "project": "项目 / 应用",
        "total_cases": "用例总数",
        "passed": "通过（PASSED）",
        "failed": "失败（FAILED）",
        "notrun": "未执行",
        "pass_rate": "通过率",
        "scope_title": "测试范围",
        "module": "模块 / 套件",
        "count": "数量",
        "legend_title": "状态说明",
        "legend_passed": "全部步骤的执行状态均为通过。",
        "legend_failed": "至少一步断言失败或执行出错，包括执行前被阻止。",
        "legend_notrun": "未执行、跳过或未执行完毕，且没有失败记录。",
        "results_title": "测试结果明细",
        "signoff_title": "签署确认",
        "signoff_note": (
            "请核对上述范围、执行状态和未执行项，确认接受后签署。"
        ),
        "prepared": "编制人",
        "reviewed": "审核人",
        "approved": "批准人",
        "sig_name": "姓名",
        "sig_role": "职务",
        "sig_date": "日期 / 签名",
        "page": "第 %s 页 / 共 %s 页",
    },
    "en": {
        "doc_title": "USER ACCEPTANCE TEST (UAT) REPORT",
        "eyebrow": "KLINE - DIVINE",
        "cover_kicker": "Test Execution Record",
        "no": "No",
        "modul": "Module / Feature",
        "test_case": "Test Case",
        "test_step": "Test Step",
        "expected": "Expected",
        "test_result": "Actual / Error",
        "status": "Status",
        "evidence": "Evidence",
        "result_percent": "Pass rate",
        "generated": "Date",
        "not_run": "NOT RUN",
        "summary_title": "Execution Summary",
        "info_title": "Document Information",
        "field": "Field",
        "value": "Value",
        "doc_type": "Document type",
        "doc_type_value": "User Acceptance Test report",
        "project": "Project / Application",
        "total_cases": "Total test cases",
        "passed": "Passed",
        "failed": "Failed",
        "notrun": "Not run",
        "pass_rate": "Pass rate",
        "scope_title": "Test Scope",
        "module": "Module / Suite",
        "count": "Cases",
        "legend_title": "Status Legend",
        "legend_passed": "All steps have a passing outcome.",
        "legend_failed": "At least one assertion failed or an execution error occurred, including blocked steps.",
        "legend_notrun": "Not started, skipped or incomplete, with no recorded failure.",
        "results_title": "Detailed Results",
        "signoff_title": "Sign-off",
        "signoff_note": (
            "Review the scope, results and unexecuted steps before signing to confirm acceptance."
        ),
        "prepared": "Prepared by",
        "reviewed": "Reviewed by",
        "approved": "Approved by",
        "sig_name": "Name",
        "sig_role": "Role",
        "sig_date": "Date / Signature",
        "page": "Page %s of %s",
    },
}


# fpdf2 内置字体（Helvetica）只能编码 Latin-1，超出该范围的字符会
# 在渲染中途抛出 FPDFUnicodeEncodingException。LLM 写的用例标题与
# 测试集名称常带排版标点，过去会让整次导出 500。
# 有 CJK 字体可用时，这套转写会被跳过 ——
# 否则会把中文标签变成 "?"。
_LATIN1_FALLBACK = str.maketrans(
    {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",
        "\u2192": "->",
        "\u2022": "-",
        "\u00a0": " ",
    }
)


def _latin1(text: str) -> str:
    """把文本收拢到 Helvetica 可编码的 Latin-1 范围。

    在没有可用 CJK 字体时的降级路径：中文会被替换成 ``?``；在 zh 场景下会先由
    ``_find_cjk_font()`` 找到字体，再由 ``_UatPdf.set_font`` 换成 Helvetica 之外的
    嵌入字体，因此根本走不到这套转写。
    """
    return text.translate(_LATIN1_FALLBACK).encode("latin-1", "replace").decode("latin-1")


# 中文字体候选链：环境变量 > 包内字体 > Windows 系统字体 > Linux 发行版常见路径。
# 字体在 Docker slim、Windows 开发机、无网络笔记本上各不相同，所以按顺序取第一个
# 能真正被 fpdf2 加载的，而不是假定某一份一定存在。
_FONT_ASSET = Path(__file__).resolve().parent.parent / "assets" / "NotoSansSC-Regular.otf"

_CJK_FONT_CANDIDATES: tuple[tuple[str | None, str], ...] = (
    ("DIVINE_UAT_FONT", ""),  # 显式覆盖：CI 与容器里指定自带的字体文件
    (None, str(_FONT_ASSET)),  # 随 divine_api 包分发的字体（wheel / npx bundle）
    (None, r"C:\Windows\Fonts\NotoSansSC-VF.ttf"),
    (None, r"C:\Windows\Fonts\Deng.ttf"),
    (None, r"C:\Windows\Fonts\msyh.ttc"),
    (None, "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    (None, "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
)


def _find_cjk_font() -> Path | None:
    """返回第一份能被 fpdf2 加载的 CJK 字体路径，找不到返回 ``None``。

    用一个临时 ``FPDF`` 实例试注册：``.ttc`` 集合字体和可变字体
    （``NotoSansSC-VF.ttf``）在 fpdf2 下未必能解析，单个候选失败就跳到下一个，
    不能让整份导出因为字体不可用而 500。
    """
    probe = FPDF()
    for env_name, fallback in _CJK_FONT_CANDIDATES:
        candidate = os.environ.get(env_name, "") if env_name else fallback
        if not candidate:
            continue
        font_path = Path(candidate)
        if not font_path.is_file():
            continue
        try:
            probe.add_font("CJK", "", str(font_path))
        except Exception:  # 任何加载失败都只意味着"这个不能用"
            continue
        return font_path
    return None


def _encodable(doc: UatDocument) -> UatDocument:
    """复制文档，并把每个渲染字符串收拢到 Latin-1。

    在入口处统一做一次，而不是散落在 30 多处绘制调用里；并且作用在副本上，调用方的
    文档保持不变。``evidence`` 不动 —— 其中是 base64 data URI，天然就是 ASCII。
    """
    return replace(
        doc,
        title=_latin1(doc.title),
        generated_at=_latin1(doc.generated_at),
        sections=[
            replace(
                section,
                module_name=_latin1(section.module_name),
                rows=[
                    replace(
                        row,
                        modul_fitur=_latin1(row.modul_fitur),
                        test_case=_latin1(row.test_case),
                        steps=[_latin1(x) for x in row.steps],
                        expected=[_latin1(x) for x in row.expected],
                        results=[_latin1(x) for x in row.results],
                    )
                    for row in section.rows
                ],
            )
            for section in doc.sections
        ],
    )


class _UatPdf(FPDF):
    """运行页眉/页脚。两者在封面页都被抑制。"""

    #: 嵌入的 CJK 字体路径；``None`` 表示只能用 Helvetica + Latin-1 降级。
    cjk_font: str | None = None

    def __init__(self, labels: dict[str, str], project: str) -> None:
        super().__init__(orientation="P", unit="mm", format="A4")
        self._labels = labels
        self._project = project

    def set_font(
        self, family: str | None = None, style: str | TextEmphasis = "", size: float = 0
    ) -> None:
        """有 CJK 字体时，把所有 Helvetica 调用重定向到嵌入字体。

        渲染器里有二十多处 ``set_font("Helvetica", "B", n)``，它们是排版细节，
        不该逐个改；统一在族名上改写即可。只注册了常规与粗体两个字脸，其它
        样式（斜体/下划线）退回常规 —— fpdf2 找不到 ``CJKI`` 会直接抛异常。
        """
        if self.cjk_font is not None and family in ("Helvetica", "CJK", ""):
            family = "CJK"
            emphasis = style if isinstance(style, str) else style.style
            if emphasis not in ("", "B"):
                style = ""
        super().set_font(family, style, size)

    def _is_cover(self) -> bool:
        # 依据页码而非标志位：``footer()`` 在页面关闭时才运行，
        # 那时封面流程早已走过去了。
        return self.page_no() == 1

    def header(self) -> None:
        """背书式页眉：产品标识 + 名称、分隔线、文档标题。

        签发文档的产品方拥有页眉；组织方每页只在页脚以背书比例出现一次。同一个页眉里放
        两个等权的标记会被读成联合品牌（两个归属主体），而这里的关系并非如此。
        """
        if self._is_cover():
            return
        _divine_mark(self, x=self.l_margin, y=6.4, size=6.6)
        text_x = self.l_margin + 9  # 留白约等于标识自身的宽度
        self.set_xy(text_x, 8)
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(*_NAVY)
        self.cell(16, 5, "DIVINE")
        self.set_draw_color(*_RULE)
        self.set_line_width(0.2)
        self.line(text_x + 17, 8, text_x + 17, 13)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*_MUTED)
        self.set_xy(text_x + 20, 8)
        self.cell(0, 5, self._labels["doc_title"])
        self.cell(0, 5, self._project, align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*_BRAND_GREEN)
        self.set_line_width(0.6)
        self.line(self.l_margin, 15, self.w - self.r_margin, 15)
        self.set_line_width(0.2)
        self.set_y(21)

    def footer(self) -> None:
        if self._is_cover():
            return
        _kline_mark(self, x=self.l_margin, y=self.h - 12.4, size=4.4)
        self.set_y(-12)
        self.set_x(self.l_margin + 6)
        self.set_font("Helvetica", "", 7.5)
        self.set_text_color(*_MUTED)
        self.cell(0, 6, "Powered by Kline", align="L")
        self.cell(0, 6, self._labels["page"] % (self.page_no(), "{nb}"), align="R")


_LOGO = Path(__file__).resolve().parent.parent / "assets" / "kline-mark.png"


def _kline_mark(pdf: FPDF, x: float, y: float, size: float) -> None:
    """从打包的 PNG 绘制 Kline 组织标识。

    PNG 随 ``divine_api`` 包一起分发（hatchling 会打包 package data），因此能跟着
    wheel 与 npx bundle 走。资源缺失不得让导出 500 —— 改用 Divine 标识顶上。
    """
    if _LOGO.is_file():
        pdf.image(str(_LOGO), x=x, y=y, h=size, keep_aspect_ratio=True)
        return
    _divine_mark(pdf, x=x, y=y, size=size)


def _divine_mark(pdf: FPDF, x: float, y: float, size: float, *, tile: bool = True) -> None:
    """以矢量方式绘制 Divine 产品标识（apps/web/public/logo.svg）。

    用矢量而不是再放一张 PNG：该标识由四个基本图元构成，在 6mm 的页眉尺寸下依旧清晰，
    也无需再打包一份资源。
    """
    u = size / 32.0  # 该 SVG 基于 32x32 网格绘制
    if tile:
        pdf.set_fill_color(*_BRAND_BG)
        pdf.rect(x, y, size, size, style="F", round_corners=True, corner_radius=7 * u)
    pdf.set_fill_color(*_BRAND_GREEN)
    pdf.rect(
        x + 8 * u,
        y + 9.5 * u,
        16 * u,
        3.4 * u,
        style="F",
        round_corners=True,
        corner_radius=1.7 * u,
    )
    pdf.set_fill_color(*_BRAND_GREEN_DIM)
    pdf.rect(
        x + 8 * u,
        y + 16.4 * u,
        7.5 * u,
        3.4 * u,
        style="F",
        round_corners=True,
        corner_radius=1.7 * u,
    )
    pdf.set_draw_color(*_BRAND_GREEN)
    pdf.set_line_width(3.2 * u)
    pdf.polyline(
        [
            (x + 18.6 * u, y + 18.9 * u),
            (x + 21.2 * u, y + 21.5 * u),
            (x + 25.8 * u, y + 16.1 * u),
        ]
    )
    pdf.set_line_width(0.2)


def _first_image(evidence: list[str]) -> BytesIO | None:
    """解码第一个 evidence data-URI，得到 fpdf2 可嵌入的流；失败时返回 None。"""
    if not evidence:
        return None
    try:
        b64 = evidence[0].split(",", 1)[1]
        buf = BytesIO(base64.b64decode(b64))
        # 只解 base64 还不够：fpdf2 在 ``output()`` 时把字节交给 Pillow，
        # 而被截断或标错类型的截图会在那里抛出
        # UnidentifiedImageError —— 离本调用点很远，表现为裸 500。
        Image.open(buf).verify()
        buf.seek(0)
        return buf
    except Exception:  # 图片有问题或缺失都不得中断导出
        return None


def _numbered(entries: list[str]) -> str:
    """只给带文本的条目编号。

    动作步骤没有 ``expected``，直接对原始列表编号会在 Test Result 列印出裸的
    "1." / "2." 标记。
    """
    return "\n".join(f"{i}. {text.strip()}" for i, text in enumerate(entries, 1) if text.strip())


def _counts(doc: UatDocument) -> dict[str, int]:
    tally = {status: 0 for status in _STATUS_ORDER}
    for section in doc.sections:
        for row in section.rows:
            tally[row.status] += 1
    return tally


def _reset_body_style(pdf: FPDF) -> None:
    """把画笔恢复成正文默认值（横幅会留下深蓝填充与白色文字）。"""
    pdf.set_fill_color(*_WHITE)
    pdf.set_draw_color(*_RULE)
    pdf.set_line_width(0.2)
    pdf.set_text_color(*_BLACK)
    pdf.set_font("Helvetica", "", 9)


def _section_title(pdf: FPDF, text: str) -> None:
    pdf.set_font("Helvetica", "B", 11)
    pdf.set_text_color(*_NAVY)
    pdf.cell(0, 7, text, new_x="LMARGIN", new_y="NEXT")
    pdf.set_draw_color(*_BRAND_GREEN)
    pdf.set_line_width(0.5)
    y = pdf.get_y() + 1.2  # 避开字母的下伸部分
    pdf.line(pdf.l_margin, y, pdf.l_margin + 24, y)
    pdf.ln(4)
    _reset_body_style(pdf)


def _key_value_table(pdf: FPDF, rows: list[tuple[str, str]], labels: dict[str, str]) -> None:
    with pdf.table(
        col_widths=(60, 120),
        text_align=("LEFT", "LEFT"),
        headings_style=FontFace(emphasis="BOLD", color=_WHITE, fill_color=_NAVY2),
        cell_fill_color=_ZEBRA,
        cell_fill_mode="EVEN_ROWS",
        line_height=6,
        padding=1.8,
    ) as table:
        table.row([labels["field"], labels["value"]])
        for key, value in rows:
            row = table.row()
            row.cell(key)
            row.cell(value)


def _cover(pdf: _UatPdf, doc: UatDocument, labels: dict[str, str]) -> None:
    # 封面一直画到底部边距；自动分页会把页脚块
    # 溢到一张空白的第二页上。
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()
    pdf.set_fill_color(*_BRAND_BG)
    pdf.rect(0, 0, pdf.w, pdf.h, style="F")

    # 品牌组合采用背书层级：签发文档的产品方
    # 居前（Divine 标识 + 字标）；组织方在其下方
    # 以背书比例署名（Kline 标识 + "powered by"），绝不与产品方等权。
    mark_size = 30.0
    mark_top = 50.0
    _divine_mark(pdf, x=pdf.l_margin, y=mark_top, size=mark_size, tile=False)
    lockup_x = pdf.l_margin + mark_size + 4
    pdf.set_xy(lockup_x, mark_top + 9)
    pdf.set_font("Helvetica", "B", 19)
    pdf.set_text_color(*_BRAND_FG)
    pdf.cell(0, 9, "DIVINE", new_x="LEFT", new_y="NEXT")
    pdf.set_x(lockup_x)
    pdf.set_font("Helvetica", "", 9.5)
    pdf.set_text_color(160, 168, 178)
    pdf.cell(0, 5, labels["doc_type_value"], new_x="LMARGIN", new_y="NEXT")

    pdf.set_xy(pdf.l_margin, 104)
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.set_text_color(*_BRAND_GREEN)
    pdf.cell(0, 6, labels["cover_kicker"].upper(), new_x="LMARGIN", new_y="NEXT")

    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 26)
    pdf.set_text_color(*_BRAND_FG)
    pdf.multi_cell(pdf.w - pdf.l_margin - pdf.r_margin, 11, labels["doc_title"], align="L")

    pdf.ln(4)
    pdf.set_draw_color(*_BRAND_GREEN)
    pdf.set_line_width(0.8)
    y = pdf.get_y()
    pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
    pdf.ln(8)

    pdf.set_x(pdf.l_margin)
    pdf.set_font("Helvetica", "B", 13)
    pdf.set_text_color(*_BRAND_FG)
    pdf.cell(0, 8, doc.title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(160, 168, 178)
    pdf.cell(0, 6, f"{labels['generated']}: {doc.generated_at}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(
        0,
        6,
        f"{labels['result_percent']}: {doc.pass_pct}%",
        new_x="LMARGIN",
        new_y="NEXT",
    )

    # 组织背书位于封面底部，即 "published by" 署名的
    # 惯常位置，尺寸仅为产品标识的一小部分。
    endorse_y = pdf.h - 32
    _kline_mark(pdf, x=pdf.l_margin, y=endorse_y, size=8)
    pdf.set_xy(pdf.l_margin + 11, endorse_y + 1.6)
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*_BRAND_GREEN)
    pdf.cell(0, 5, "powered by kline", new_x="LMARGIN", new_y="NEXT")
    pdf.set_xy(pdf.l_margin + 11, endorse_y + 5.4)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(130, 138, 148)
    pdf.cell(0, 5, f"Generated by Divine  -  {doc.generated_at}", new_x="LMARGIN", new_y="NEXT")
    pdf.set_auto_page_break(auto=True, margin=18)


def _summary(pdf: _UatPdf, doc: UatDocument, labels: dict[str, str]) -> None:
    pdf.add_page()
    _reset_body_style(pdf)
    _section_title(pdf, labels["summary_title"])

    tally = _counts(doc)
    total = sum(tally.values())
    _key_value_table(
        pdf,
        [
            (labels["doc_type"], labels["doc_type_value"]),
            (labels["project"], doc.title),
            (labels["generated"], doc.generated_at),
            (labels["total_cases"], str(total)),
            (labels["passed"], str(tally["PASSED"])),
            (labels["failed"], str(tally["FAILED"])),
            (labels["notrun"], str(tally["NOT RUN"])),
            (labels["pass_rate"], f"{doc.pass_pct}%"),
        ],
        labels,
    )

    pdf.ln(6)
    _section_title(pdf, labels["scope_title"])
    with pdf.table(
        col_widths=(120, 30, 30),
        text_align=("LEFT", "CENTER", "CENTER"),
        headings_style=FontFace(emphasis="BOLD", color=_WHITE, fill_color=_NAVY2),
        cell_fill_color=_ZEBRA,
        cell_fill_mode="EVEN_ROWS",
        line_height=6,
        padding=1.8,
    ) as table:
        table.row([labels["module"], labels["count"], labels["status"]])
        for section in doc.sections:
            passed = sum(1 for row in section.rows if row.status == "PASSED")
            row = table.row()
            row.cell(section.module_name)
            row.cell(str(len(section.rows)))
            row.cell(f"{passed}/{len(section.rows)}")

    pdf.ln(6)
    _section_title(pdf, labels["legend_title"])
    legend = (
        ("PASSED", labels["legend_passed"]),
        ("FAILED", labels["legend_failed"]),
        ("NOT RUN", labels["legend_notrun"]),
    )
    for status, text in legend:
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(*_STATUS_COLOR[status])
        display = labels["not_run"] if status == "NOT RUN" else status
        pdf.cell(38, 6, display)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(*_INK)
        pdf.cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")


def _results(pdf: _UatPdf, doc: UatDocument, labels: dict[str, str]) -> None:
    pdf.add_page()
    _reset_body_style(pdf)
    _section_title(pdf, labels["results_title"])

    headings = [
        labels[key]
        for key in ("no", "modul", "test_case", "test_step", "expected", "test_result", "status", "evidence")
    ]
    for index, section in enumerate(doc.sections):
        if index:
            pdf.ln(4)
        pdf.set_fill_color(*_NAVY2)
        pdf.set_text_color(*_WHITE)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 7, section.module_name, align="C", fill=True, new_x="LMARGIN", new_y="NEXT")
        # 重置横幅留下的画笔状态：否则表格正文会
        # 继承深蓝填充，整份文档看起来像一块蓝色。
        _reset_body_style(pdf)
        pdf.set_font("Helvetica", "", 8)
        with pdf.table(
            col_widths=(8, 14, 19, 22, 23, 30, 16, 20),
            text_align=("CENTER", "LEFT", "LEFT", "LEFT", "LEFT", "LEFT", "CENTER", "CENTER"),
            headings_style=FontFace(emphasis="BOLD", color=_WHITE, fill_color=_NAVY2),
            cell_fill_color=_ZEBRA,
            cell_fill_mode="EVEN_ROWS",
            line_height=5,
            padding=1.5,
        ) as table:
            table.row(headings)
            for r in section.rows:
                row = table.row()
                row.cell(str(r.no))
                row.cell(r.modul_fitur)
                row.cell(r.test_case)
                row.cell(_numbered(r.steps))
                row.cell(_numbered(r.expected))
                row.cell(_numbered(r.results))
                disp = labels["not_run"] if r.status == "NOT RUN" else r.status
                row.cell(disp, style=FontFace(emphasis="BOLD", color=_STATUS_COLOR[r.status]))
                img = _first_image(r.evidence)
                if img is not None:
                    row.cell(img=img, img_fill_width=True)
                else:
                    row.cell("")


def _signoff(pdf: _UatPdf, doc: UatDocument, labels: dict[str, str]) -> None:
    pdf.add_page()
    _reset_body_style(pdf)
    _section_title(pdf, labels["signoff_title"])
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(*_INK)
    pdf.multi_cell(0, 5, labels["signoff_note"], align="L")
    pdf.ln(6)

    width = (pdf.w - pdf.l_margin - pdf.r_margin - 8) / 3
    top = pdf.get_y()
    for index, role in enumerate(("prepared", "reviewed", "approved")):
        x = pdf.l_margin + index * (width + 4)
        pdf.set_xy(x, top)
        pdf.set_fill_color(*_NAVY2)
        pdf.set_text_color(*_WHITE)
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(width, 7, labels[role], align="C", fill=True)
        pdf.set_draw_color(*_RULE)
        pdf.rect(x, top + 7, width, 46)
        pdf.set_text_color(*_MUTED)
        pdf.set_font("Helvetica", "", 8)
        # 上方留签名空间，方框内是三行带横线的字段。
        for line, key in enumerate(("sig_name", "sig_role", "sig_date")):
            base = top + 33 + line * 6
            pdf.set_xy(x + 2, base)
            pdf.cell(width - 4, 4, f"{labels[key]}:", align="L")
            pdf.line(x + 2, base + 5, x + width - 2, base + 5)
    pdf.set_y(top + 53 + 8)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*_MUTED)
    pdf.cell(
        0,
        5,
        f"{doc.title}  -  {doc.generated_at}  -  {labels['result_percent']}: {doc.pass_pct}%",
        align="C",
    )


def render_pdf(doc: UatDocument) -> bytes:
    """把文档渲染成 PDF 字节（fpdf2）。纯函数、确定性、不依赖 LLM。

    先由 ``_find_cjk_font()`` 找到字体 → 嵌入并注册为后备字体（能取到就用）；再逐个
    绘制 —— 标签是人名或英文（Latin-1 可编码）就直写，否则走 ``_latin1()`` 转写
    （中文会变成 ``?``，而不是让整次导出 500）。
    """
    labels = _LABELS.get(doc.locale, _LABELS["zh"])
    cjk_font = _find_cjk_font()
    if cjk_font is None:
        labels = _LABELS["en"]
        doc = _encodable(doc)
    pdf = _UatPdf(labels, doc.title)
    if cjk_font is not None:
        # 同一份文件同时注册常规与粗体：fpdf2 的表格标题校验会直接查
        # ``fonts["cjkb"]``，只注册常规字脸会在 ``pdf.table(headings_style=...)``
        # 里抛 "corresponding font style"。
        pdf.add_font("CJK", "", str(cjk_font))
        pdf.add_font("CJK", "B", str(cjk_font))
        pdf.cjk_font = str(cjk_font)
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.alias_nb_pages()
    pdf.set_title(f"{labels['doc_title']} - {doc.title}")
    pdf.set_author("Divine by Kline")
    pdf.set_creator("Divine")

    _cover(pdf, doc, labels)
    _summary(pdf, doc, labels)
    _results(pdf, doc, labels)
    _signoff(pdf, doc, labels)

    return bytes(pdf.output())


# ruff: noqa: RUF001, RUF002, RUF003 -- zh 标签里的全角标点必须原样进 PDF
