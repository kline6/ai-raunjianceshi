"""失败包序列化器 + 本地运行加载器 + MCP 工具测试。

序列化函数是纯函数（Task 2-4）。加载器读取冻结的真实执行
fixture（Task 1）。工具把它接进 MCP 包络（Task 6）。

"""

from __future__ import annotations

from pathlib import Path

from divine_lifecycle.failure_context import (
    FailedCase,
    build_failure_markdown,
    excerpt_console,
    excerpt_dom,
    excerpt_network,
    load_failed_cases,
)

FIXTURE = Path(__file__).parent / "fixtures" / "failed_run" / "output"


def _case() -> FailedCase:
    return FailedCase(
        title="checkout-flow",
        failed_step_index=4,
        total_steps=7,
        step_description='click "#submit-btn"',
        error_message="TimeoutError: waiting for #submit-btn (30s)",
        error_stack="Trace: ...\n  at click ...",
        failed_selector="#submit-btn",
        dom="<form id='checkout'><button id='submit-button' disabled>Pay</button></form>",
        console=[{"level": "error", "message": "POST /api/cart 500"}],
        network=[
            {
                "method": "POST",
                "url": "/api/cart",
                "status": 500,
                "response_body": '{"error":"inventory timeout"}',
            }
        ],
        evidence_links={
            "screenshot": "file:///tmp/shot.png",
            "video": "file:///tmp/v.webm",
        },
    )


_DOM = """
<html><body>
<header><nav>menu very long here {filler}</nav></header>
<form id="checkout">
  <input name="qty" value="1">
  <button id="submit-button" disabled>Pay now</button>
</form>
<footer>copyright</footer>
</body></html>
""".replace("{filler}", "x" * 5000)


def test_console_keeps_only_error_and_warning() -> None:
    lines = [
        {"level": "info", "message": "app started"},
        {"level": "error", "message": "POST /api/cart 500"},
        {"level": "warning", "message": "deprecated API"},
        {"level": "debug", "message": "noise"},
    ]
    out = excerpt_console(lines, max_lines=20)
    assert out == ["[error] POST /api/cart 500", "[warning] deprecated API"]


def test_console_caps_line_count() -> None:
    lines = [{"level": "error", "message": f"e{i}"} for i in range(100)]
    out = excerpt_console(lines, max_lines=10)
    assert len(out) == 10
    assert out[-1] == "[error] e99"  # 保留最后一条（离失败最近）


def test_network_keeps_only_non_2xx() -> None:
    entries = [
        {"method": "GET", "url": "/ok", "status": 200},
        {
            "method": "POST",
            "url": "/api/cart",
            "status": 500,
            "response_body": '{"error": "inventory timeout"}',
        },
        {"method": "GET", "url": "/redirect", "status": 302},
    ]
    out = excerpt_network(entries, max_entries=10)
    assert len(out) == 1
    assert "POST /api/cart -> 500" in out[0]
    assert "inventory timeout" in out[0]


def test_network_truncates_huge_response_body() -> None:
    entries = [{"method": "POST", "url": "/x", "status": 500, "response_body": "A" * 10_000}]
    out = excerpt_network(entries, max_entries=10)
    assert len(out[0]) < 600  # 正文被截断，而非整段搬运


def test_dom_excerpt_contains_area_around_failed_selector() -> None:
    out = excerpt_dom(_DOM, failed_selector="#submit-btn", max_chars=2000)
    # 精确选择器不存在 —— 相似候选（token 重叠 'submit'）**必须**出现
    assert "submit-button" in out
    assert len(out) <= 2000
    assert "xxxxx" not in out  # 离选择器很远的填充内容不搬运


def test_dom_excerpt_exact_match_included() -> None:
    out = excerpt_dom(_DOM, failed_selector="#checkout", max_chars=2000)
    assert 'id="checkout"' in out


def test_dom_excerpt_no_selector_returns_head_slice() -> None:
    out = excerpt_dom(_DOM, failed_selector="", max_chars=500)
    assert len(out) <= 500


def test_markdown_contains_all_sections() -> None:
    md = build_failure_markdown([_case()])
    assert "## Test: checkout-flow" in md
    assert "step 4/7" in md
    assert "TimeoutError" in md
    assert "submit-button" in md  # DOM 摘录
    assert "POST /api/cart -> 500" in md  # 网络
    assert "[error] POST /api/cart 500" in md  # 控制台
    assert "file:///tmp/shot.png" in md  # 证据链接


def test_markdown_respects_total_budget() -> None:
    huge = _case()
    huge.dom = "<div class='submit'>" + "y" * 100_000 + "</div>"
    huge.console = [{"level": "error", "message": "e" * 500} for _ in range(500)]
    md = build_failure_markdown([huge], budget_bytes=8192)
    assert len(md.encode()) <= 8192


def test_multiple_failures_all_present_within_budget() -> None:
    md = build_failure_markdown([_case(), _case()], budget_bytes=8192)
    assert md.count("## Test:") == 2
    assert len(md.encode()) <= 8192


def test_load_failed_cases_from_local_output() -> None:
    cases = load_failed_cases(FIXTURE)
    assert len(cases) == 1  # 只有 TC002 失败；TC001 通过
    c = cases[0]
    assert c.title  # 用例标题已填充
    assert "TimeoutError" in c.error_message  # 内层消息，而不是原始 trace
    assert c.total_steps == 4
    assert c.failed_step_index == 3  # sidecar 中 FAILED 的那一步
    assert "click #submit-btn" in c.step_description
    # 上下文 sidecar 已接通
    assert c.failed_selector == "#submit-btn"
    assert "submit-button" in c.dom
    assert any("500" in n for n in excerpt_network(c.network))
    assert any("error" in str(line.get("level")) for line in c.console)
    # 证据 -> 能真正解析的绝对 file:// URI
    assert "screenshot" in c.evidence_links
    assert c.evidence_links["screenshot"].startswith("file://")


def test_load_failed_cases_missing_output_dir() -> None:
    # 完全没有先前执行 -> 空列表，永不抛异常。
    assert load_failed_cases(Path("/nonexistent/divine/output")) == []


def test_full_bundle_from_fixture_within_budget() -> None:
    # 端到端：真实 fixture -> 加载器 -> markdown，8 KB 硬预算不破。
    md = build_failure_markdown(load_failed_cases(FIXTURE))
    assert "## Test:" in md
    assert "#submit-btn" in md or "submit-button" in md
    assert len(md.encode()) <= 8192


def test_budget_never_exceeded_with_pathological_inputs() -> None:
    # 多个失败用例，每个都带巨型 DOM + 数百行控制台输出 +
    # 长错误。8192 字节上限无论如何都必须守住。
    cases = [
        FailedCase(
            title="t" * 300 + str(i),
            failed_step_index=i,
            total_steps=99,
            step_description="click " + "z" * 2000,
            error_message="Boom " * 400,
            error_stack="stack " * 1000,
            failed_selector="#target",
            dom="<div class='target'>" + "w" * 200_000 + "</div>",
            console=[{"level": "error", "message": "x" * 400} for _ in range(300)],
            network=[
                {
                    "method": "POST",
                    "url": "/api/" + "u" * 300,
                    "status": 500,
                    "response_body": "b" * 5000,
                }
                for _ in range(50)
            ],
            evidence_links={"screenshot": "file:///tmp/a.png", "video": "file:///tmp/b.webm"},
        )
        for i in range(25)
    ]
    md = build_failure_markdown(cases, budget_bytes=8192)
    assert len(md.encode()) <= 8192


def _write_config(tmp_path: Path, out_name: str) -> Path:
    cfg = tmp_path / "divine.config.json"
    cfg.write_text(
        '{"mode": "frontend", "projectName": "t", "projectPath": ".", '
        '"baseUrl": "http://localhost:3000", "output": "' + out_name + '", '
        '"server": {"autostart": false, "startCommand": ""}}',
        encoding="utf-8",
    )
    return cfg


def test_get_failure_context_tool_envelope(tmp_path: Path) -> None:
    import shutil

    from divine_lifecycle.tools import TOOLS, get_failure_context

    assert "get_failure_context" in TOOLS

    shutil.copytree(FIXTURE, tmp_path / "out")
    cfg = _write_config(tmp_path, "out")

    envelope = get_failure_context(str(cfg))
    assert envelope["success"] is True
    ctx = envelope["data"]["failure_context"]
    assert "## Test:" in ctx
    assert len(ctx.encode()) <= 8192
    assert envelope["data"]["failed_cases"] == 1


def test_get_failure_context_without_prior_run(tmp_path: Path) -> None:
    from divine_lifecycle.tools import get_failure_context

    cfg = _write_config(tmp_path, "out")  # 没有创建 "out" 目录
    envelope = get_failure_context(str(cfg))
    assert envelope["success"] is False
    assert "run" in envelope["summary"].lower()  # 明确提示：没有先前执行


def test_get_failure_context_run_without_failures(tmp_path: Path) -> None:
    import json as _json
    import shutil

    from divine_lifecycle.tools import get_failure_context

    shutil.copytree(FIXTURE, tmp_path / "out")
    # 把那条失败用例翻成 PASSED，于是这次执行没有失败。
    sj = tmp_path / "out" / "reports" / "summary.json"
    data = _json.loads(sj.read_text())
    for r in data["results"]:
        r["status"] = "PASSED"
    sj.write_text(_json.dumps(data))
    cfg = _write_config(tmp_path, "out")

    envelope = get_failure_context(str(cfg))
    assert envelope["success"] is True
    assert envelope["data"]["failed_cases"] == 0
    assert envelope["data"]["failure_context"] == ""
