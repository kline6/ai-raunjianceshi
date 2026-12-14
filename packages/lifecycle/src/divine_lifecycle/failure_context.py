"""失败包序列化器：智能摘录，而不是整段倾倒。

消费方 = LLM/代理的上下文窗口。规则（spec P0 #4）：
console -> 仅 error/warning；network -> 仅非 2xx；DOM -> 失败选择器周围的子树；
总输出按字节预算（默认 8 KB）。这里的一切都是孤立测试过的小纯函数，外加一个
把最近一次本地运行的输出目录读成 ``FailedCase`` 记录的加载器。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

_BODY_SNIPPET = 400
_FAIL_STATES = ("FAILED", "ERROR")


def _as_int(value: object, default: int = 0) -> int:
    try:
        return int(value) if isinstance(value, (str, bytes, int, float)) else default
    except ValueError:
        return default


def excerpt_console(lines: list[dict[str, object]], *, max_lines: int = 20) -> list[str]:
    kept = [
        f"[{line.get('level')}] {line.get('message', '')}"
        for line in lines
        if str(line.get("level", "")).lower() in ("error", "warning", "warn")
    ]
    return kept[-max_lines:]  # last = 离失败点最近的那次


def excerpt_network(entries: list[dict[str, object]], *, max_entries: int = 10) -> list[str]:
    out: list[str] = []
    for entry in entries:
        status = _as_int(entry.get("status"))
        # 2xx 成功与 3xx 重定向都是正常的 —— 只暴露真正的失败。
        if 200 <= status < 400:
            continue
        line = f"{entry.get('method', '?')} {entry.get('url', '?')} -> {status}"
        body = str(entry.get("response_body", "")).strip()
        if body:
            line += f" — {body[:_BODY_SNIPPET]}"
        out.append(line)
    return out[-max_entries:]


def _selector_tokens(selector: str) -> list[str]:
    # "#submit-btn" -> ["submit", "btn"]; ".foo bar" -> ["foo", "bar"]
    return [t for t in re.split(r"[^a-zA-Z0-9]+", selector) if len(t) >= 3]


def _line_matches_tokens(line: str, tokens: list[str]) -> bool:
    lowered = line.lower()
    return any(token.lower() in lowered for token in tokens)


def _ordered_indexes(indexes: set[int]) -> list[int]:
    ordered = list(indexes)
    ordered.sort()
    return ordered


def _dict_items(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def excerpt_dom(dom: str, *, failed_selector: str, max_chars: int = 2000) -> str:
    """把 DOM 裁剪到失败选择器附近的若干行 + 相似候选。

    ponytail：按行做 token 重叠的启发式，而不是 HTML 解析器 —— 若该启发式
    哪天显得太粗，再升级为结构化匹配。
    """
    lines = dom.splitlines()
    tokens = _selector_tokens(failed_selector)
    if not tokens:
        return dom[:max_chars]

    hits = [index for index, line in enumerate(lines) if _line_matches_tokens(line, tokens)]
    if not hits:
        return dom[:max_chars]

    hit_set = set(hits)
    keep: set[int] = set()
    for i in hits:
        keep.update(range(max(0, i - 2), min(len(lines), i + 3)))  # 前后 2 行上下文
    out_lines: list[str] = []
    last = -10
    for i in _ordered_indexes(keep):
        if i > last + 1:
            out_lines.append("…")
        text = lines[i].strip()
        # 单独一个超长行（例如压缩过/巨大的属性）不能把命中行埋掉
        # 也不能撑爆预算。上下文行裁短；真正命中的行保留得更长。
        cap = 400 if i in hit_set else 120
        if len(text) > cap:
            text = text[:cap] + "…"
        out_lines.append(text)
        last = i
    return "\n".join(out_lines)[:max_chars]


def suggest_selectors(failed_selector: str, dom: str = "") -> list[str]:
    """为失败的步骤生成最多 3 个可自愈的备选选择器。"""
    suggestions: list[str] = []
    tokens = _selector_tokens(failed_selector)

    if dom and tokens:
        for line in dom.splitlines():
            if not _line_matches_tokens(line, tokens):
                continue
            m_test = re.search(r'data-test(?:id)?=["\']([^"\']+)["\']', line, re.I)
            if m_test:
                cand = f'page.get_by_test_id("{m_test.group(1)}")'
                if cand not in suggestions:
                    suggestions.append(cand)
            m_name = re.search(r'\bname=["\']([^"\']+)["\']', line, re.I)
            if m_name:
                cand = f'[name="{m_name.group(1)}"]'
                if cand not in suggestions:
                    suggestions.append(cand)
            m_ph = re.search(r'\bplaceholder=["\']([^"\']+)["\']', line, re.I)
            if m_ph:
                cand = f'page.get_by_placeholder("{m_ph.group(1)}")'
                if cand not in suggestions:
                    suggestions.append(cand)
            m_aria = re.search(r'\baria-label=["\']([^"\']+)["\']', line, re.I)
            if m_aria:
                cand = f'page.get_by_label("{m_aria.group(1)}")'
                if cand not in suggestions:
                    suggestions.append(cand)
            m_title = re.search(r'\btitle=["\']([^"\']+)["\']', line, re.I)
            if m_title:
                cand = f'page.get_by_title("{m_title.group(1)}")'
                if cand not in suggestions:
                    suggestions.append(cand)
            m_btn = re.search(r"<(button|a)\b[^>]*>([^<]+)</\1>", line, re.I)
            if m_btn:
                tag, text = m_btn.group(1).lower(), m_btn.group(2).strip()
                role = "button" if tag == "button" else "link"
                cand = f'page.get_by_role("{role}", name="{text}")'
                if text and cand not in suggestions:
                    suggestions.append(cand)
            if len(suggestions) >= 3:
                break

    clean_sel = failed_selector.strip()
    if clean_sel.startswith("#"):
        tok = clean_sel.lstrip("#")
        for s in (f'[name="{tok}"]', f'page.get_by_test_id("{tok}")', f"button#{tok}"):
            if s not in suggestions and s != clean_sel:
                suggestions.append(s)
    elif 'name="' in clean_sel or "name='" in clean_sel:
        m = re.search(r'name=["\']([^"\']+)["\']', clean_sel)
        if m:
            val = m.group(1)
            for s in (
                f"#{val}",
                f'page.get_by_placeholder("{val.capitalize()}")',
                f'[data-testid="{val}"]',
            ):
                if s not in suggestions:
                    suggestions.append(s)
    elif "get_by_role" in clean_sel:
        m = re.search(r'name=["\']([^"\']+)["\']', clean_sel)
        if m:
            val = m.group(1)
            for s in (
                f'button:has-text("{val}")',
                f'[aria-label="{val}"]',
                f'.btn:has-text("{val}")',
            ):
                if s not in suggestions:
                    suggestions.append(s)

    _IGNORE_TOKENS = frozenset(
        {"page", "get", "by", "role", "label", "text", "test", "id", "locator", "first"}
    )
    for tok in tokens:
        if tok.lower() in _IGNORE_TOKENS:
            continue
        cand = f'[data-testid*="{tok}"]'
        if cand not in suggestions and cand != clean_sel:
            suggestions.append(cand)

    return suggestions[:3]


@dataclass
class FailedCase:
    title: str
    failed_step_index: int
    total_steps: int
    step_description: str
    error_message: str
    error_stack: str = ""
    failed_selector: str = ""
    dom: str = ""
    console: list[dict[str, object]] = field(default_factory=list)
    network: list[dict[str, object]] = field(default_factory=list)
    evidence_links: dict[str, str] = field(default_factory=dict)
    classification: str = ""  # 来自运行数据的可选失败标签（STALE/FLAKE/...）
    suggested_selectors: list[str] = field(default_factory=list)


def build_failure_markdown(cases: list[FailedCase], *, budget_bytes: int = 8192) -> str:
    """把失败用例渲染成一个有预算的 markdown 包（<= budget_bytes）。

    字节上限是硬性的：最后一步按编码后的字节切片，因此多字节内容不可能
    偷偷把输出顶超预算。
    """
    if not cases:
        return ""
    per_case = max(1024, budget_bytes // max(1, len(cases)))
    sections = [_render_case(c, per_case) for c in cases]
    out = "\n\n---\n\n".join(sections)
    return out.encode()[:budget_bytes].decode(errors="ignore")


def _render_case(c: FailedCase, budget: int) -> str:
    dom_budget = budget // 3
    header = f"## Test: {c.title} — FAIL at step {c.failed_step_index}/{c.total_steps}"
    if c.classification:
        header += f" [{c.classification}]"
    parts = [
        header,
        f"**Step {c.failed_step_index}/{c.total_steps}**: {c.step_description}",
        f"**Error**: {c.error_message[:500]}",
    ]
    if c.dom:
        parts.append(
            "**DOM at failure** (excerpt):\n```html\n"
            + excerpt_dom(c.dom, failed_selector=c.failed_selector, max_chars=dom_budget)
            + "\n```"
        )
    console = excerpt_console(c.console)
    if console:
        parts.append("**Console** (error/warning only):\n" + "\n".join(console))
    network = excerpt_network(c.network)
    if network:
        parts.append("**Network** (failures only):\n" + "\n".join(network))
    if c.evidence_links:
        links = " · ".join(f"[{k}]({v})" for k, v in c.evidence_links.items())
        parts.append(f"**Evidence**: {links}")
    if c.suggested_selectors:
        items = "\n".join(f"{i + 1}. `{s}`" for i, s in enumerate(c.suggested_selectors))
        parts.append(f"**Suggested Selectors (Self-Healing)**:\n{items}")
    return "\n\n".join(parts)


# --------------------------------------------------------------------------- #
# 加载器：最近一次本地运行的输出目录 -> list[FailedCase]
# --------------------------------------------------------------------------- #


def _inner_error(error: str) -> str:
    """最后一行非空 traceback = 真正的错误信息（例如 'TimeoutError: …'）。"""
    lines = [ln.strip() for ln in (error or "").splitlines() if ln.strip()]
    return lines[-1] if lines else (error or "").strip()


def _failed_step(steps: list[dict[str, object]], total: int) -> tuple[int, str]:
    """第一个 FAILED/ERROR 步骤 -> (index, description)。找不到则回退到最后一步。"""
    for s in steps:
        if str(s.get("status", "")).upper() in _FAIL_STATES:
            return _as_int(s.get("index")), str(s.get("description", ""))
    if steps:
        last = steps[-1]
        return _as_int(last.get("index"), total), str(last.get("description", ""))
    return total, ""


def _file_uri(mode_dir: Path, name: str) -> str | None:
    """相对的证据文件名 -> 绝对 file:// URI；文件已不存在则为 None。

    缺失的证据直接跳过，绝不致命 —— 部分包总比没有包好。
    """
    if not name:
        return None
    p = (mode_dir / name).resolve()
    return p.as_uri() if p.is_file() else None


def _evidence_links(result: dict[str, object], mode_dir: Path) -> dict[str, str]:
    links: dict[str, str] = {}
    shot = _file_uri(mode_dir, str(result.get("screenshot", "")))
    if shot:
        links["screenshot"] = shot
    video = _file_uri(mode_dir, str(result.get("video", "")))
    if video:
        links["video"] = video
    return links


def _context_sidecar(mode_dir: Path, test_id: str) -> dict[str, object]:
    """可选的 ``<TC>.context.json``（dom/console/network/failedSelector）。

    开启证据录制开关时由前端录制器写出；纯本地运行没有该文件，因此缺失是
    正常的 —— 返回 {}。
    """
    p = mode_dir / f"{test_id}.context.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_failed_cases(output_dir: Path) -> list[FailedCase]:
    """把最近一次本地运行的输出目录读成 FailedCase 记录。

    事实来源：``reports/summary.json``（== ``summary_to_json(RunSummary)``）。
    只返回 FAILED/ERROR 的用例。证据文件名解析为绝对 ``file://`` URI；文件缺失
    时丢弃该链接而不是抛错。当录制器写过可选的 ``<TC>.context.json`` 旁车文件时，
    DOM/console/network 取自其中（服务端来源的上下文是后续工作，同样是 FailedCase）。
    """
    root = Path(output_dir)
    summary_json = root / "reports" / "summary.json"
    if not summary_json.is_file():
        return []
    try:
        summary = json.loads(summary_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(summary, dict):
        return []

    mode = str(summary.get("mode", "")).strip()
    mode_dir = root / mode if mode else root
    results = summary.get("results")
    if not isinstance(results, list):
        return []

    cases: list[FailedCase] = []
    for result in results:
        if not isinstance(result, dict):
            continue
        if str(result.get("status", "")).upper() not in _FAIL_STATES:
            continue
        steps = _dict_items(result.get("steps"))
        total = len(steps) or 1
        step_index, step_desc = _failed_step(steps, total)
        ctx = _context_sidecar(mode_dir, str(result.get("testId", "")))
        console = ctx.get("console")
        network = ctx.get("network")
        cases.append(
            FailedCase(
                title=str(result.get("title") or result.get("testId") or "untitled"),
                failed_step_index=step_index,
                total_steps=total,
                step_description=step_desc,
                error_message=_inner_error(str(result.get("error", ""))),
                error_stack=str(result.get("error", "")),
                failed_selector=str(ctx.get("failedSelector", "")),
                dom=str(ctx.get("dom", "")),
                console=_dict_items(console),
                network=_dict_items(network),
                evidence_links=_evidence_links(result, mode_dir),
                suggested_selectors=suggest_selectors(
                    str(ctx.get("failedSelector", "")), str(ctx.get("dom", ""))
                ),
            )
        )
    return cases
