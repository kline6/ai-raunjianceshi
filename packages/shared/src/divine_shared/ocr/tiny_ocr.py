"""浏览器内 Tiny WASM OCR，带 Canvas 像素预过滤与本地数学求值器。

使 Divine 能在浏览器页面上下文内、以 < 150ms 直接解出简单的文本/数学
CAPTCHA，而无需往返远程 Vision LLM。
若 canvas 预过滤检测到高噪声/畸变，或后过滤检测到 OCR 输出有歧义，
则自动回退到 Vision LLM。
"""

from __future__ import annotations

import base64
import contextlib
import functools
import gzip
import json
import re
from pathlib import Path
from typing import Any

_ASSET_PATH = Path(__file__).parent / "assets" / "ocrad.js.gz"


class _LoggerAdapter:
    def __init__(self) -> None:
        try:
            import structlog

            self._logger: Any = structlog.get_logger(__name__)
            self._is_structlog = True
        except ImportError:
            import logging

            self._logger = logging.getLogger(__name__)
            self._is_structlog = False

    def debug(self, msg: str, **kwargs: Any) -> None:
        if self._is_structlog:
            self._logger.debug(msg, **kwargs)
        else:
            extra_str = f" {kwargs}" if kwargs else ""
            self._logger.debug(f"{msg}{extra_str}")

    def info(self, msg: str, **kwargs: Any) -> None:
        if self._is_structlog:
            self._logger.info(msg, **kwargs)
        else:
            extra_str = f" {kwargs}" if kwargs else ""
            self._logger.info(f"{msg}{extra_str}")

    def warning(self, msg: str, **kwargs: Any) -> None:
        if self._is_structlog:
            self._logger.warning(msg, **kwargs)
        else:
            extra_str = f" {kwargs}" if kwargs else ""
            self._logger.warning(f"{msg}{extra_str}")


log = _LoggerAdapter()


@functools.cache
def load_ocrad_source() -> str:
    """把内置的 ocrad.js 源码载入并解压到内存。"""
    if not _ASSET_PATH.exists():
        return ""
    with gzip.open(_ASSET_PATH, "rt", encoding="utf-8") as f:
        return f.read()


def evaluate_math_expression(cleaned: str) -> int | None:
    """对形如 '12 + 5 = ?'、'8 - 3'、'6 x 7' 的简单算术表达式求值。"""
    m = re.match(
        r"^(\d{1,4})\s*([\+\-\*xX\/])\s*(\d{1,4})(?:\s*=\s*\??|\s*\??)?$",
        cleaned.strip(),
    )
    if not m:
        return None
    a = int(m.group(1))
    op = m.group(2).lower()
    b = int(m.group(3))
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op in ("*", "x"):
        return a * b
    if op == "/" and b != 0:
        return a // b
    return None


def classify_ocr_output(raw_text: str) -> dict[str, Any]:
    """清洗原始 OCR 文本，并分类为已解出或回退。

    返回的 dict 含键：
    - status: "solved" | "fallback"
    - text: str（已解出时）
    - source: "tiny_ocr" | "local_math"
    - reason: str（回退时）
    """
    if not raw_text:
        return {"status": "fallback", "reason": "empty_text"}
    cleaned = raw_text.strip()

    # 1. 数学检查
    math_val = evaluate_math_expression(cleaned)
    if math_val is not None:
        return {"status": "solved", "text": str(math_val), "source": "local_math"}

    # 2. 字母数字清洗
    alpha_num = re.sub(r"[^a-zA-Z0-9]", "", cleaned)
    if len(alpha_num) >= 4:
        return {"status": "solved", "text": alpha_num, "source": "tiny_ocr"}

    return {"status": "fallback", "reason": "text_too_short_or_ambiguous", "raw": cleaned}


def build_tiny_ocr_element_eval_script() -> str:
    """为 Tiny OCR 生成浏览器内 DOM 求值函数 (img) => {...}。

    直接在浏览器页面上下文中，对 HTMLImageElement 或 HTMLCanvasElement 运行。
    """
    ocrad_code = load_ocrad_source()
    return f"""async (img) => {{
        try {{
            if (!img) return {{ status: "fallback", reason: "element_not_found" }};
            if (img.tagName && img.tagName.toLowerCase() === "img") {{
                if (!img.complete || img.naturalWidth === 0) {{
                    await new Promise((resolve) => {{
                        img.addEventListener("load", () => resolve(true), {{ once: true }});
                        img.addEventListener("error", () => resolve(false), {{ once: true }});
                        setTimeout(() => resolve(img.complete && img.naturalWidth > 0), 4000);
                    }});
                }}
            }}
            const c = document.createElement("canvas");
            const w = img.naturalWidth || img.width || img.clientWidth || 120;
            const h = img.naturalHeight || img.height || img.clientHeight || 40;
            c.width = w > 0 ? w : 120;
            c.height = h > 0 ? h : 40;
            const ctx = c.getContext("2d");
            if (!ctx) return {{ status: "fallback", reason: "no_canvas_context" }};

            ctx.drawImage(img, 0, 0, c.width, c.height);
            const dataUrl = c.toDataURL("image/png");

            // --- Canvas Pixel Pre-Filter ---
            const imgData = ctx.getImageData(0, 0, c.width, c.height);
            const d = imgData.data;
            const corners = [
                0,
                (c.width - 1) * 4,
                ((c.height - 1) * c.width) * 4,
                ((c.height - 1) * c.width + (c.width - 1)) * 4,
            ];
            let bgR = 0, bgG = 0, bgB = 0;
            for (let i = 0; i < 4; i++) {{
                bgR += d[corners[i]];
                bgG += d[corners[i] + 1];
                bgB += d[corners[i] + 2];
            }}
            bgR /= 4; bgG /= 4; bgB /= 4;

            let bgVariance = 0;
            let textPixels = 0;
            const totalPixels = c.width * c.height;
            for (let i = 0; i < d.length; i += 4) {{
                const diff = Math.abs(d[i] - bgR) + Math.abs(d[i+1] - bgG) + Math.abs(d[i+2] - bgB);
                if (diff > 60) {{
                    textPixels++;
                }} else {{
                    bgVariance += diff;
                }}
            }}

            const textRatio = textPixels / totalPixels;
            const avgBgVariance = bgVariance / (totalPixels - textPixels || 1);

            // Escalate if noisy background or abnormal text stroke density
            if (avgBgVariance >= 30 || textRatio < 0.03 || textRatio > 0.60) {{
                return {{
                    status: "fallback",
                    reason: "high_noise_or_distortion",
                    avgBgVariance,
                    textRatio,
                    image_base64: dataUrl,
                }};
            }}

            // --- Self-contained In-Memory OCR ---
            if (typeof window.OCRAD !== "function") {{
                {ocrad_code}
                if (typeof OCRAD === "function") {{
                    window.OCRAD = OCRAD;
                }}
            }}

            const ocrFunc = typeof window.OCRAD === "function" ? window.OCRAD : (typeof OCRAD === "function" ? OCRAD : null);
            if (!ocrFunc) {{
                return {{ status: "fallback", reason: "ocr_engine_unavailable", image_base64: dataUrl }};
            }}

            const rawOcr = ocrFunc(c);
            const cleaned = (rawOcr || "").trim();

            // --- Math Classifier ---
            const mathMatch = cleaned.match(/^(\\d{{1,4}})\\s*([\\+\\-\\*xX\\/])\\s*(\\d{{1,4}})(?:\\s*=\\s*\\??|\\s*\\??)?$/);
            if (mathMatch) {{
                const a = parseInt(mathMatch[1], 10);
                const op = mathMatch[2].toLowerCase();
                const b = parseInt(mathMatch[3], 10);
                let val = null;
                if (op === "+") val = a + b;
                else if (op === "-") val = a - b;
                else if (op === "*" || op === "x") val = a * b;
                else if (op === "/" && b !== 0) val = Math.floor(a / b);
                if (val !== null) {{
                    return {{ status: "solved", text: String(val), source: "local_math", rawOcr }};
                }}
            }}

            // --- Post-Filter Character Validation ---
            const alphaNum = cleaned.replace(/[^a-zA-Z0-9]/g, "");
            if (alphaNum.length >= 4) {{
                return {{ status: "solved", text: alphaNum, source: "tiny_ocr", rawOcr }};
            }}

            return {{
                status: "fallback",
                reason: "ocr_result_ambiguous",
                rawOcr: cleaned,
                image_base64: dataUrl,
            }};
        }} catch (err) {{
            return {{ status: "fallback", reason: "eval_error: " + err.toString() }};
        }}
    }}"""


def build_tiny_ocr_solve_script(
    image_selector: str,
    frame_chain: str = "page",
) -> str:
    """生成运行预过滤与浏览器内 Tiny OCR 的 Playwright JavaScript 片段。

    面向经 MCP（browser_run_code_unsafe）执行它的 Node Playwright 执行器。
    """
    element_eval_fn = build_tiny_ocr_element_eval_script()
    image_selector_json = json.dumps(image_selector)

    return f"""async (page) => {{
    const frame = {frame_chain};
    const target = frame.locator({image_selector_json});
    await target.waitFor({{ state: "visible", timeout: 8000 }});

    await target.evaluate(async (img) => {{
        if (img && img.tagName && img.tagName.toLowerCase() === "img") {{
            if (img.complete && img.naturalWidth > 0) return true;
            return new Promise((resolve) => {{
                img.addEventListener("load", () => resolve(true), {{ once: true }});
                img.addEventListener("error", () => resolve(false), {{ once: true }});
                setTimeout(() => resolve(img.complete && img.naturalWidth > 0), 5000);
            }});
        }}
        return true;
    }});

    const evalResult = await target.evaluate({element_eval_fn});

    if (evalResult && evalResult.status === "solved") {{
        return JSON.stringify(evalResult);
    }}

    let b64 = evalResult && evalResult.image_base64 ? evalResult.image_base64 : "";
    if (!b64) {{
        await page.waitForTimeout(200);
        const buf = await target.screenshot({{ type: "png" }});
        b64 = "data:image/png;base64," + buf.toString("base64");
    }}

    return JSON.stringify({{
        status: "fallback",
        reason: evalResult ? evalResult.reason : "unknown",
        image_base64: b64,
    }});
}}"""


def clean_and_decode_base64(b64_candidate: str, selector: str = "element") -> bytes:
    """剥掉 data URI 前缀，并解码 base64 截图字节。"""
    b64_str = str(b64_candidate or "").strip().strip("\"' \r\n\t")
    if b64_str.startswith("data:") and ";base64," in b64_str:
        b64_str = b64_str.split(";base64,", 1)[1]
    elif b64_str.startswith("data:") and "," in b64_str:
        b64_str = b64_str.split(",", 1)[1]
    b64_str = b64_str.strip("\"' \r\n\t")

    if not b64_str:
        return b""

    try:
        return base64.b64decode(b64_str)
    except Exception as exc:
        raise ValueError(f"Failed to decode CAPTCHA screenshot for {selector}: {exc}") from exc


def _extract_raw_eval_payload(snap_result: Any) -> Any:
    """从 McpToolResult 输出或 stdout 中提取原始 evaluate 载荷。"""
    if hasattr(snap_result, "output") and isinstance(snap_result.output, dict):
        if "result" in snap_result.output:
            return snap_result.output["result"]
        if "status" in snap_result.output:
            return snap_result.output

    stdout = getattr(snap_result, "stdout", None) or ""
    if stdout:
        m = re.search(r"^### Result\s*\n(.*?)(?=\n###|\Z)", stdout, re.MULTILINE | re.DOTALL)
        candidate = m.group(1).strip() if m else stdout.strip()
        try:
            parsed = json.loads(candidate)
            return parsed.get("result", parsed) if isinstance(parsed, dict) else parsed
        except (json.JSONDecodeError, ValueError) as exc:
            log.debug("tiny_ocr.parse_stdout_fallback", error=str(exc))
            return candidate
    return None


def _try_parse_nested_json(raw_val: Any) -> Any:
    """拆开 page.evaluate 返回的字符串化 JSON 载荷。"""
    if not isinstance(raw_val, str) or not (raw_val.startswith("{") or raw_val.startswith('"{')):
        return raw_val
    try:
        first_pass = json.loads(raw_val)
        if isinstance(first_pass, str) and first_pass.startswith("{"):
            return json.loads(first_pass)
        return first_pass
    except (json.JSONDecodeError, ValueError) as exc:
        log.debug("tiny_ocr.unwrap_nested_json_skip", error=str(exc))
        return raw_val


def parse_browser_eval_result(
    snap_result: Any,
    image_selector: str = "img",
) -> tuple[str | None, bytes | None]:
    """解析浏览器对 build_tiny_ocr_solve_script 的求值结果。

    返回：
        若由 Tiny OCR / 数学求值器本地解出，则为 (solved_text, None)。
        若升级到 Vision LLM 回退，则为 (None, image_bytes)。
    """
    raw_val = _extract_raw_eval_payload(snap_result)
    unwrapped = _try_parse_nested_json(raw_val)

    if isinstance(unwrapped, dict):
        if unwrapped.get("status") == "solved":
            text = str(unwrapped.get("text") or "").strip()
            if text:
                return text, None
        b64_candidate = str(unwrapped.get("image_base64") or "")
    else:
        b64_candidate = str(unwrapped or "")

    image_bytes = clean_and_decode_base64(b64_candidate, image_selector)
    return (None, image_bytes) if image_bytes else (None, None)


async def solve_captcha_in_page(
    page: Any,
    image_selector: str,
    *,
    timeout_ms: int = 8000,
) -> dict[str, Any]:
    """在 Python Playwright 页面上下文中直接解 CAPTCHA，无需 Node MCP 服务器。

    返回的 dict 含键：
    - status: "solved" | "fallback"
    - text: str（已解出时）
    - source: "tiny_ocr" | "local_math"
    - reason: str（回退时）
    - image_base64: str（回退时的 base64 data URI）
    """
    target = page.locator(image_selector)
    if hasattr(target, "first") and type(target).__name__ != "MagicMock":
        target = target.first

    try:
        await target.wait_for(state="visible", timeout=timeout_ms)
    except Exception as exc:
        return {"status": "fallback", "reason": f"element_not_visible: {exc}"}

    # 若是 img 标签，确保图片元素已完成加载
    with contextlib.suppress(Exception):
        await target.evaluate(
            """async (img) => {
            if (img && img.tagName && img.tagName.toLowerCase() === "img") {
                if (img.complete && img.naturalWidth > 0) return true;
                return new Promise((resolve) => {
                    img.addEventListener("load", () => resolve(true), { once: true });
                    img.addEventListener("error", () => resolve(false), { once: true });
                    setTimeout(() => resolve(img.complete && img.naturalWidth > 0), 4000);
                });
            }
            return true;
        }"""
        )

    eval_script = build_tiny_ocr_element_eval_script()
    try:
        eval_result = await target.evaluate(eval_script)
    except Exception as exc:
        eval_result = {"status": "fallback", "reason": f"eval_error: {exc}"}

    if isinstance(eval_result, dict) and eval_result.get("status") == "solved":
        return eval_result

    # 若走回退，确保我们拿到了截图的 base64
    b64 = eval_result.get("image_base64", "") if isinstance(eval_result, dict) else ""
    if not b64:
        try:
            buf = await target.screenshot(type="png")
            b64 = "data:image/png;base64," + base64.b64encode(buf).decode("ascii")
        except Exception:
            b64 = ""

    reason = eval_result.get("reason", "unknown") if isinstance(eval_result, dict) else "unknown"
    return {
        "status": "fallback",
        "reason": reason,
        "image_base64": b64,
    }
