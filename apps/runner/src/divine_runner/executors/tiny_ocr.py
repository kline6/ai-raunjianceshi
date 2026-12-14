"""浏览器内 Tiny WASM OCR：Canvas 像素预过滤 + 本地数学求值器。

为向后兼容，从 divine_shared.ocr.tiny_ocr 再导出。
"""

from __future__ import annotations

from divine_shared.ocr.tiny_ocr import (
    build_tiny_ocr_element_eval_script,
    build_tiny_ocr_solve_script,
    classify_ocr_output,
    clean_and_decode_base64,
    evaluate_math_expression,
    load_ocrad_source,
    parse_browser_eval_result,
    solve_captcha_in_page,
)

__all__ = [
    "build_tiny_ocr_element_eval_script",
    "build_tiny_ocr_solve_script",
    "classify_ocr_output",
    "clean_and_decode_base64",
    "evaluate_math_expression",
    "load_ocrad_source",
    "parse_browser_eval_result",
    "solve_captcha_in_page",
]
