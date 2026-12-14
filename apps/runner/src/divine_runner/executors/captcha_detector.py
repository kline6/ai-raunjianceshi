"""与 Divine 启发式规则一致的 DOM 验证码检测器。

为向后兼容，从 divine_shared.ocr.captcha_detector 再导出。
"""

from __future__ import annotations

from divine_shared.ocr.captcha_detector import (
    CAPTCHA_HINT_PATTERN,
    SUBMIT_TRIGGER_PATTERN,
    CaptchaDetectResult,
    build_detect_captcha_script,
    has_captcha_hint,
    is_submit_action,
)

__all__ = [
    "CAPTCHA_HINT_PATTERN",
    "SUBMIT_TRIGGER_PATTERN",
    "CaptchaDetectResult",
    "build_detect_captcha_script",
    "has_captcha_hint",
    "is_submit_action",
]
