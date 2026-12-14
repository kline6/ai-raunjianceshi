"""PR 评论渲染器 —— 纯 markdown，不关心 forge（GitHub/GitLab/等）。"""

from __future__ import annotations

# 标记 upsert：任一 forge 的 publisher 都按此字符串定位旧评论并原地更新
COMMENT_MARKER = "<!-- divine-report -->"

_EXCERPT_LIMIT = 1500  # 注释里每个失败用例一段；完整包通过 get_failure_context 获取


def render_pr_comment(
    *,
    cases: list[dict[str, object]],
    passed: int,
    failed: int,
    duration_ms: int | None,
    dashboard_url: str,
) -> str:
    total = passed + failed
    icon = "✅" if failed == 0 else "❌"
    duration = f" in {duration_ms / 1000:.0f}s" if duration_ms else ""
    lines = [
        COMMENT_MARKER,
        f"## Divine — {passed}/{total} passed {icon}{duration}",
        "",
        "| Case | Status | Evidence |",
        "|------|--------|----------|",
    ]
    for c in cases:
        status = "✅" if c.get("status") == "PASS" else "❌"
        ev = c.get("evidence_url", "")
        ev_cell = f"[view]({ev})" if ev else "—"
        lines.append(f"| {c['title']} | {status} | {ev_cell} |")

    failures = [c for c in cases if c.get("status") != "PASS" and c.get("failure_excerpt")]
    if failures:
        lines += ["", "<details><summary>Failure detail</summary>", ""]
        for c in failures:
            lines += [
                f"### {c['title']}",
                "```",
                str(c["failure_excerpt"])[:_EXCERPT_LIMIT],
                "```",
                "",
            ]
        lines.append("</details>")

    if dashboard_url:
        lines += ["", f"[Full report & videos]({dashboard_url})"]
    return "\n".join(lines)
