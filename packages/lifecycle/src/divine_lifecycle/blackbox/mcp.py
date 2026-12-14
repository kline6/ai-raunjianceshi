"""黑盒引擎的 MCP 工具实现。

每个工具接受普通 JSON 关键字参数，返回标准生命周期信封
（``success/summary/data/artifacts/errors``），使 IDE 代理（Claude Code、Cursor、
Codex）可以把它们串起来：discover → graph → generate → run → summarize。状态以
JSON 文件形式落在该次运行的输出目录下，因此每个阶段也能在新会话中单独调用。
每次调用的配置解析：显式的 ``config_path``（带 ``ui`` 段的 divine.config.json）
优先；没有配置文件时，仅传 ``url``/``username``/``password`` 即可走快速路径。
"""

from __future__ import annotations

import functools
import json
import re
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from divine_lifecycle.blackbox.models import BlackboxUiConfig, DiscoveryResult
from divine_lifecycle.frontend_runtime import ensure_browser
from divine_lifecycle.models import Mode, PlanCase, PlanStep, Priority
from divine_lifecycle.paths import Paths, build_paths
from divine_lifecycle.tool_result import envelope as _envelope

if TYPE_CHECKING:
    from collections.abc import Callable


def _plan_steps(raw_steps: list[dict[str, object]]) -> list[PlanStep]:
    return [
        PlanStep(type=str(step["type"]), description=str(step["description"])) for step in raw_steps
    ]


def _string_tags(raw_tags: list[object]) -> list[str]:
    return [str(tag) for tag in raw_tags]


def _case_steps_payload(raw_steps: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        {
            "order": index + 1,
            "action": step["description"],
            "expected": step["description"] if step["type"] == "assertion" else "",
        }
        for index, step in enumerate(raw_steps)
    ]


def _parse_fill_call(f: re.Match[str]) -> dict[str, object]:
    loc = f.group(1).strip()
    raw = f.group(2).strip()
    val = raw[1:-1] if raw.startswith(('"', "'")) and raw.endswith(('"', "'")) else raw

    field_name = "field"
    m_ph = re.search(
        r'placeholder\s*=\s*["\'](.*?)["\']|get_by_placeholder\s*\(\s*["\'](.*?)["\']',
        loc,
    )
    if m_ph:
        field_name = m_ph.group(1) or m_ph.group(2)
    elif "name=" in loc:
        m_n = re.search(r'name=["\'](.*?)["\']', loc)
        if m_n:
            field_name = m_n.group(1)

    m_loc = re.search(r'locator\s*\(\s*["\'](.*?)["\']\s*\)', loc)
    sel = f'[placeholder="{field_name}"]' if m_ph else (m_loc.group(1) if m_loc else loc)
    if (".first" in loc or m_ph or "name=" in loc) and "nth=" not in sel:
        sel = f"{sel} >> nth=0"
    return {
        "action": f"Fill {field_name}",
        "expected": "",
        "code": json.dumps(
            {
                "tool": "browser_type",
                "arguments": {"target": sel, "selector": sel, "text": val},
            }
        ),
        "mcp_provider": "playwright-mcp",
        "target_kind": "FE_WEB",
    }


def extract_steps_from_automation_code(
    code: str,
    target_url: str = "",
    fallback_steps: list[dict[str, object]] | None = None,
) -> list[dict[str, object]]:
    """把生成的 Playwright 测试文件解析为可执行的 TCM 步骤（含工具代码）。"""
    import re

    if not code:
        return _case_steps_payload(fallback_steps or [])
    executed_code = code
    body_match = re.search(
        r"async def _body\(page\):(.*?)(?=async def run_test|\Z)", code, re.DOTALL
    )
    if body_match:
        body_code = body_match.group(1)
        if "_bb_login" not in body_code:
            executed_code = body_code

    pattern = re.compile(
        r'_begin\s*\(\s*["\'](action|assertion)["\']\s*,\s*["\'](.*?)["\']\s*\)(.*?)(?=_begin|\Z)',
        re.DOTALL,
    )
    extracted: list[dict[str, object]] = []

    for m in pattern.finditer(executed_code):
        st_type = m.group(1)
        st_desc = m.group(2)
        st_body = m.group(3)

        fill_calls = list(re.finditer(r"await\s+(.+?)\.fill\((.*?)\)", st_body))
        click_calls = list(re.finditer(r"await\s+(.+?)\.click\(\)", st_body))
        goto_calls = list(re.finditer(r'goto\s*\(\s*f?["\'](.*?)["\']', st_body))
        upload_calls = list(re.finditer(r"set_input_files\s*\((.*?)\)", st_body))

        if st_type != "assertion" and (
            "captcha" in st_desc.lower() or "captcha" in st_body.lower()
        ):
            c_input = "#captcha"
            c_img = "#img-captcha"
            m_desc = re.search(r"Solve CAPTCHA on\s+(.+?)\s+into\s+(.+)", st_desc, re.I)
            if m_desc:
                c_img = m_desc.group(1).strip()
                c_input = m_desc.group(2).strip()
            else:
                m_img = re.search(r'image_selector\s*=\s*["\'](.*?)["\']', st_body)
                if m_img:
                    c_img = m_img.group(1)
                m_in = re.search(r'input_selector\s*=\s*["\'](.*?)["\']', st_body) or re.search(
                    r'locator\s*\(\s*["\'](.*?)["\']\s*\)', st_body
                )
                if m_in:
                    c_input = m_in.group(1)
            extracted.append(
                {
                    "action": st_desc,
                    "expected": "",
                    "code": json.dumps(
                        {
                            "tool": "browser_solve_captcha",
                            "arguments": {
                                "selector": c_img,
                                "image_selector": c_img,
                                "input_selector": c_input,
                                "captcha_type": "auto",
                                "refresh_target": c_img,
                            },
                        }
                    ),
                    "mcp_provider": "playwright-mcp",
                    "target_kind": "FE_WEB",
                }
            )
        elif len(fill_calls) > 1:
            for f in fill_calls:
                extracted.append(_parse_fill_call(f))
        elif len(fill_calls) == 1:
            loc = fill_calls[0].group(1).strip()
            raw = fill_calls[0].group(2).strip()
            val = raw[1:-1] if raw.startswith(('"', "'")) and raw.endswith(('"', "'")) else raw
            m_ph = re.search(
                r'placeholder\s*=\s*["\'](.*?)["\']|get_by_placeholder\s*\(\s*["\'](.*?)["\']',
                loc,
            )
            m_loc = re.search(r'locator\s*\(\s*["\'](.*?)["\']\s*\)', loc)
            sel = (
                f'[placeholder="{m_ph.group(1) or m_ph.group(2)}"]'
                if m_ph
                else (m_loc.group(1) if m_loc else loc)
            )
            if (".first" in loc or m_ph) and "nth=" not in sel:
                sel = f"{sel} >> nth=0"
            extracted.append(
                {
                    "action": st_desc,
                    "expected": "",
                    "code": json.dumps(
                        {
                            "tool": "browser_type",
                            "arguments": {"target": sel, "selector": sel, "text": val},
                        }
                    ),
                    "mcp_provider": "playwright-mcp",
                    "target_kind": "FE_WEB",
                }
            )
        elif goto_calls:
            raw_url = goto_calls[0].group(1)
            clean_url = (
                raw_url.replace("{BASE_URL}", target_url.rstrip("/")) if target_url else raw_url
            )
            extracted.append(
                {
                    "action": st_desc,
                    "expected": "",
                    "code": json.dumps(
                        {"tool": "browser_navigate", "arguments": {"url": clean_url}}
                    ),
                    "mcp_provider": "playwright-mcp",
                    "target_kind": "FE_WEB",
                }
            )
        elif click_calls:
            loc = click_calls[0].group(1).strip()
            sel = (
                'button[type="submit"] >> nth=0'
                if ("submit" in loc or "Login" in loc)
                else "button >> nth=0"
            )
            extracted.append(
                {
                    "action": st_desc,
                    "expected": "",
                    "code": json.dumps(
                        {
                            "tool": "browser_click",
                            "arguments": {"target": sel, "selector": sel},
                        }
                    ),
                    "mcp_provider": "playwright-mcp",
                    "target_kind": "FE_WEB",
                }
            )
        elif upload_calls:
            raw_upload = upload_calls[0].group(1).strip()
            file_paths = ["test.txt"]
            if raw_upload.startswith("["):
                with suppress(Exception):
                    file_paths = json.loads(raw_upload.replace("'", '"'))
            extracted.append(
                {
                    "action": st_desc,
                    "expected": "",
                    "code": json.dumps(
                        {
                            "tool": "browser_upload_file",
                            "arguments": {
                                "target": "input[type='file']",
                                "selector": "input[type='file']",
                                "paths": file_paths,
                            },
                        }
                    ),
                    "mcp_provider": "playwright-mcp",
                    "target_kind": "FE_WEB",
                }
            )
        elif st_type == "assertion":
            m_text = re.search(
                r'(?:to_have_text|contains|to_contain_text)\s*\(\s*["\'](.*?)["\']\)',
                st_body,
            )
            assert_text = m_text.group(1).strip() if m_text else ""
            if not assert_text and "not in page.url" not in st_body:
                m_quote = re.search(r'["\']([^"\']{3,})["\']', st_desc)
                if m_quote:
                    assert_text = m_quote.group(1).strip()

            wait_args: dict[str, object] = (
                {"text": assert_text} if (assert_text and len(assert_text) >= 2) else {"time": 1}
            )
            extracted.append(
                {
                    "action": st_desc,
                    "expected": st_desc,
                    "code": json.dumps({"tool": "browser_wait_for", "arguments": wait_args}),
                    "mcp_provider": "playwright-mcp",
                    "target_kind": "FE_WEB",
                }
            )

    if not extracted:
        return _case_steps_payload(fallback_steps or [])

    for idx, s in enumerate(extracted):
        s["order"] = idx + 1
    return extracted


def _parameterize_single_step(
    st: dict[str, object],
    schema: list[str],
    row_values: dict[str, str],
) -> dict[str, object]:
    st_copy = dict(st)
    code_str = str(st["code"] if "code" in st and st["code"] else "")  # noqa: RUF019
    if not code_str:
        return st_copy

    parsed: dict[str, Any] | None = None
    with suppress(json.JSONDecodeError, TypeError, ValueError):
        loaded = json.loads(code_str)
        if isinstance(loaded, dict):
            parsed = loaded

    if parsed is not None:
        tool_val = parsed["tool"] if "tool" in parsed and parsed["tool"] else ""  # noqa: RUF019
        step_tool_name = str(tool_val).lower()
        step_payload_args = parsed["arguments"] if "arguments" in parsed else None  # noqa: SIM401
        if isinstance(step_payload_args, dict) and step_tool_name in (
            "browser_type",
            "browser.type",
        ):
            raw_text = (
                str(step_payload_args["text"])
                if "text" in step_payload_args and step_payload_args["text"]  # noqa: RUF019
                else ""
            )
            if "target" in step_payload_args:
                target_val = step_payload_args["target"]
            elif "selector" in step_payload_args:
                target_val = step_payload_args["selector"]
            else:
                target_val = ""
            target = str(target_val or "").lower()
            act_val = st["action"] if "action" in st else ""  # noqa: SIM401
            act = str(act_val or "").lower()

            var_name = ""
            if "user" in target or "user" in act:
                var_name = "username"
            elif "pass" in target or "pass" in act:
                var_name = "password"
            elif "email" in target or "email" in act:
                var_name = "email"

            if (
                var_name
                and raw_text
                and not (raw_text.startswith("{{") and raw_text.endswith("}}"))
            ):
                if var_name not in schema:
                    schema.append(var_name)
                row_values[var_name] = raw_text
                step_payload_args["text"] = f"{{{{{var_name}}}}}"
                parsed["arguments"] = step_payload_args
                st_copy["code"] = json.dumps(parsed)
    return st_copy


def build_default_dataset_from_steps(
    steps: list[dict[str, object]],
) -> tuple[list[dict[str, object]], list[str], list[dict[str, Any]]]:
    """把步骤自动参数化为整洁的 {{var}} 绑定，并构造默认 DDT 场景。"""
    schema: list[str] = []
    row_values: dict[str, str] = {}
    parameterized_steps: list[dict[str, object]] = []

    parameterized_steps = [_parameterize_single_step(st, schema, row_values) for st in steps]

    rows: list[dict[str, Any]] = []
    if schema:
        rows.append(
            {
                "id": "row-default",
                "name": "Default Scenario",
                "enabled": True,
                "is_default": True,
                "isDefault": True,
                "values": row_values,
            }
        )

    return parameterized_steps, schema, rows


def _missing_screenshots(raw_steps: list[dict[str, Any]]) -> int:
    """旁车步骤引用了文件已不存在的截图（证据丢失）。"""
    return sum(
        1
        for step in raw_steps
        if isinstance(step.get("screenshot"), str)
        and step["screenshot"]
        and not Path(step["screenshot"]).is_file()
    )


def _result_steps_payload(
    raw_steps: list[dict[str, Any]], upload: Callable[[str, str], str]
) -> list[dict[str, object]]:
    payload: list[dict[str, object]] = []
    for index, step in enumerate(raw_steps):
        screenshot = step.get("screenshot")
        screenshot_url = ""
        if isinstance(screenshot, str) and Path(screenshot).is_file():
            screenshot_url = upload(screenshot, "image/png")
        payload.append(
            {
                "order": step.get("index", index + 1),
                "type": step.get("type", "action"),
                "description": step.get("description", ""),
                "outcome": step.get("status", "PASSED"),
                "screenshot": screenshot_url,
            }
        )
    return payload


def _resolve(
    config_path: str = "",
    url: str = "",
    username: str = "",
    password: str = "",
    max_routes: int = 0,
    storage_state_path: str = "",
    **_: Any,
) -> tuple[BlackboxUiConfig, Paths]:
    ui = BlackboxUiConfig()
    # 绝对路径：runner 以 cwd=<测试目录> 执行测试，因此相对的
    # 输出根会被重复解析。
    out_dir = Path("divine-output").resolve()
    if config_path:
        from divine_lifecycle.config import load_config

        cfg = load_config(config_path)
        if isinstance(cfg.ui, BlackboxUiConfig):
            ui = cfg.ui
        if not ui.target_url:
            ui.target_url = cfg.base_url
        if not ui.auth.username:
            ui.auth.username = cfg.auth.username
            ui.auth.password = cfg.auth.password
        out_dir = cfg.output_dir
    if url:
        from urllib.parse import urlsplit

        parsed = urlsplit(url)
        if parsed.scheme and parsed.netloc:
            ui.target_url = f"{parsed.scheme}://{parsed.netloc}"
            if parsed.path and parsed.path != "/":
                ui.auth.login_url = parsed.path
        else:
            ui.target_url = url.rstrip("/")
    if username:
        ui.auth.username = username
    if password:
        ui.auth.password = password
    if max_routes:
        ui.crawl.max_routes = int(max_routes)
    if storage_state_path:
        ui.storage_state_path = storage_state_path
    if not ui.target_url:
        raise ValueError("no target: pass url=… or a config_path with ui.targetUrl/baseUrl")
    paths = build_paths(out_dir, Mode.FRONTEND)
    paths.ensure()
    return ui, paths


def _evidence_dir(paths: Paths) -> Path:
    return paths.tmp_dir / "blackbox"


def _save_discovery(paths: Paths, discovery: DiscoveryResult) -> str:
    p = paths.tmp_dir / "discovery.json"
    p.write_text(json.dumps(discovery.to_json(), indent=2), encoding="utf-8")
    return str(p)


def _load_discovery(paths: Paths) -> DiscoveryResult | None:
    p = paths.tmp_dir / "discovery.json"
    if not p.is_file():
        return None
    return DiscoveryResult.from_json(json.loads(p.read_text(encoding="utf-8")))


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #


def blackbox_discover_app(**kwargs: Any) -> dict[str, Any]:
    """完整发现：识别登录、执行登录、爬取、采集证据、保存 JSON。"""
    from divine_lifecycle.blackbox.crawler import discover
    from divine_lifecycle.blackbox.graph import build_graph
    from divine_lifecycle.blackbox.reporter import summarize, write_report

    ui, paths = _resolve(**kwargs)
    discovery = discover(ui, _evidence_dir(paths))
    disc_path = _save_discovery(paths, discovery)
    graph = build_graph(discovery)
    graph_path = paths.tmp_dir / "interaction_graph.json"
    graph_path.write_text(json.dumps(graph, indent=2), encoding="utf-8")
    report_path = write_report(summarize(discovery, graph=graph), paths.reports_dir)
    return _envelope(
        success=not discovery.errors,
        summary=(
            f"discovered {len(discovery.pages)} route(s); "
            f"login {'ok' if discovery.login_probe.success else ('detected' if discovery.login else 'not found')}"
        ),
        data=summarize(discovery, graph=graph),
        artifacts=[
            disc_path,
            str(graph_path),
            report_path,
            *(
                [str(_evidence_dir(paths) / "intercepted_api_calls.json")]
                if (_evidence_dir(paths) / "intercepted_api_calls.json").is_file()
                else []
            ),
        ],
        errors=discovery.errors,
    )


def blackbox_detect_login(**kwargs: Any) -> dict[str, Any]:
    """在目标的登录页识别登录表单（不需要凭证）。"""
    from divine_lifecycle.blackbox.crawler import analyze_single_page
    from divine_lifecycle.blackbox.detector import detect_login_form

    ui, paths = _resolve(**kwargs)
    page = analyze_single_page(ui, ui.auth.login_url or "/login", _evidence_dir(paths))
    form = detect_login_form(page, ignore_testids=ui.crawl.ignore_testids)
    return _envelope(
        success=form.found(),
        summary="login form detected" if form.found() else "no login form found",
        data={"login": form.to_json(), "pattern": page.pattern},
        artifacts=[page.screenshot] if page.screenshot else [],
    )


def blackbox_perform_login(**kwargs: Any) -> dict[str, Any]:
    """识别并真正执行登录；报告应用最终落在哪里。"""
    from divine_lifecycle.blackbox.crawler import discover

    ui, paths = _resolve(**kwargs)
    ui.crawl.max_routes = 2  # 仅登录页 + 落地页
    discovery = discover(ui, _evidence_dir(paths))
    probe = discovery.login_probe
    return _envelope(
        success=probe.success,
        summary=(
            f"login {'succeeded' if probe.success else 'failed'}"
            + (f" — landed on {probe.landed_route}" if probe.landed_route else "")
        ),
        data={
            "login": discovery.login.to_json() if discovery.login else None,
            "probe": probe.to_json(),
        },
    )


def blackbox_crawl_routes(**kwargs: Any) -> dict[str, Any]:
    """登录 + BFS 爬取；返回路由图（discover 的别名，更偏数据）。"""
    result = blackbox_discover_app(**kwargs)
    data = result.get("data", {})
    return _envelope(
        success=bool(result.get("success")),
        summary=f"crawled {data.get('routesDiscovered', 0)} route(s)",
        data={
            "routeMap": data.get("routeMap", {}),
            "skippedRoutes": data.get("skippedRoutes", []),
        },
        artifacts=list(result.get("artifacts", [])),
        errors=list(result.get("errors", [])),
    )


def blackbox_analyze_page(**kwargs: Any) -> dict[str, Any]:
    """分析单个页面/路由：模式分类 + 交互元素。"""
    from divine_lifecycle.blackbox.crawler import analyze_single_page

    page_url = str(kwargs.pop("page_url", "") or kwargs.pop("route", "") or "/")
    ui, paths = _resolve(**kwargs)
    page = analyze_single_page(ui, page_url, _evidence_dir(paths))
    return _envelope(
        success=not page.blank,
        summary=f"{page.route}: pattern={page.pattern}",
        data=page.to_json(),
        artifacts=[page.screenshot] if page.screenshot else [],
    )


def blackbox_handle_gateway(
    action_trigger: str = "",
    gateway_type: str = "role_or_tenant",
    target_value: str = "",
    **kwargs: Any,
) -> dict[str, Any]:
    """执行登录后的中间网关交互（角色/租户、条款、OTP）。"""
    from divine_lifecycle.blackbox.crawler import handle_gateway

    if not action_trigger:
        return _envelope(
            success=False,
            summary="missing action_trigger",
            errors=["action_trigger is required"],
        )
    try:
        ui, paths = _resolve(**kwargs)
        res = handle_gateway(
            ui,
            _evidence_dir(paths),
            action_trigger,
            gateway_type=gateway_type,
            target_value=target_value,
        )
        artifacts = []
        if res.get("storage_state_path"):
            artifacts.append(res["storage_state_path"])
        if res.get("screenshot"):
            artifacts.append(res["screenshot"])
        return _envelope(
            success=res.get("success", False),
            summary=(
                f"gateway '{gateway_type}' handled via {action_trigger} — "
                f"landed on {res.get('landed_route', '/')}"
            ),
            data=res,
            artifacts=artifacts,
        )
    except Exception as exc:
        return _envelope(
            success=False,
            summary=f"gateway handling failed: {exc}"[:200],
            errors=[str(exc)],
        )


def blackbox_build_interaction_graph(**kwargs: Any) -> dict[str, Any]:
    """基于已保存的发现产物构造交互图。"""
    from divine_lifecycle.blackbox.graph import build_graph

    _, paths = _resolve(**kwargs)
    discovery = _load_discovery(paths)
    if discovery is None:
        return _envelope(False, "no discovery.json — run blackbox_discover_app first")
    graph = build_graph(discovery)
    graph_path = paths.tmp_dir / "interaction_graph.json"
    graph_path.write_text(json.dumps(graph, indent=2), encoding="utf-8")
    return _envelope(
        True,
        f"graph: {len(graph['nodes'])} node(s), {len(graph['edges'])} edge(s)",
        data=graph,
        artifacts=[str(graph_path)],
    )


def blackbox_generate_playwright_tests(**kwargs: Any) -> dict[str, Any]:
    """基于已保存的发现生成 Playwright 测试。

    始终生成确定性基线；传 ``prd_file``（markdown）则通过工作区 LLM
    追加 PRD 驱动的语义用例（PRD 上传流程）。
    """
    from divine_lifecycle.blackbox.generator import export_blackbox_tests
    from divine_lifecycle.serialize import plan_to_json

    prd_file = str(kwargs.pop("prd_file", "") or "")
    ui, paths = _resolve(**kwargs)
    discovery = _load_discovery(paths)
    if discovery is None:
        return _envelope(False, "no discovery.json — run blackbox_discover_app first")
    llm = None
    prd_context = ""
    if prd_file:
        import os as _os

        from divine_lifecycle.blackbox.prd_ingest import load_prd
        from divine_lifecycle.llm_bridge import RemoteLlmClient

        prd_doc = load_prd(prd_file)
        (paths.tmp_dir / "prd_ingest.json").write_text(
            json.dumps(prd_doc.to_json(), indent=2), encoding="utf-8"
        )
        prd_context = prd_doc.as_prompt_context()
        api_url = _os.environ.get("DIVINE_API_URL", "")
        token = _os.environ.get("DIVINE_API_KEY", "")
        if api_url and token:
            llm = RemoteLlmClient(api_url, token)
    cases = export_blackbox_tests(discovery, ui, paths, llm=llm, prd_context=prd_context)
    paths.test_plan_json.write_text(json.dumps(plan_to_json(cases), indent=2), encoding="utf-8")
    manifest = [{"id": c.id, "title": c.title, "file": c.automation_file} for c in cases]
    (paths.tmp_dir / "blackbox_cases.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return _envelope(
        True,
        f"generated {len(cases)} test case(s)",
        data={"cases": manifest},
        artifacts=[str(paths.test_file(str(c.automation_file))) for c in cases],
    )


def blackbox_run_playwright_tests(**kwargs: Any) -> dict[str, Any]:
    """执行生成的测试；返回每个用例的结果 + 证据。"""
    from divine_lifecycle.models import TestResult
    from divine_lifecycle.publish import PublishSession
    from divine_lifecycle.retest import resolve_binding
    from divine_lifecycle.runner import run_tests
    from divine_lifecycle.serialize import results_to_json

    ui, paths = _resolve(**kwargs)
    manifest_path = paths.tmp_dir / "blackbox_cases.json"
    if not manifest_path.is_file():
        return _envelope(False, "no generated tests — run blackbox_generate_playwright_tests first")
    plan = json.loads(paths.test_plan_json.read_text(encoding="utf-8"))
    cases = [
        PlanCase(
            id=str(item["id"]),
            title=str(item["title"]),
            description=str(item.get("description", "")),
            category=str(item.get("category", "Blackbox")),
            priority=Priority(str(item.get("priority", "Medium"))),
            source_ref=str(item.get("source_ref", "bb:run")),
            steps=_plan_steps(item.get("steps", [])),
            automation_file=str(item.get("automation_file", "")),
            tags=_string_tags(item.get("tags", [])),
        )
        for item in plan
    ]

    publish_session: PublishSession | None = None
    publish_started = False
    config_path = str(kwargs.get("config_path", "divine.config.json") or "divine.config.json")
    import os as _os

    if _os.environ.get("DIVINE_API_URL") and _os.environ.get("DIVINE_API_KEY"):
        from divine_lifecycle.config import load_config

        config = load_config(config_path)
        config.publish.suite_name = f"{ui.target_url.split('//')[-1]} blackbox"
        publish_session = PublishSession(
            config,
            cases,
            paths,
            binding=resolve_binding(config, recreate=bool(kwargs.get("recreate_project", False))),
        )
        publish_started = bool(publish_session.start().get("started"))

    def _publish_one(result: TestResult) -> None:
        if publish_session is not None and publish_started:
            publish_session.append(result)

    results = run_tests(
        cases,
        paths.mode_dir,
        selected_ids=None,
        timeout_sec=120,
        on_result=_publish_one,
        env={
            "DIVINE_TARGET_BASE_URL": ui.target_url,
            "DIVINE_TEST_USERNAME": ui.auth.username,
            "DIVINE_TEST_PASSWORD": ui.auth.password,
        },
    )
    payload = results_to_json(results)
    (paths.tmp_dir / "blackbox_results.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    passed = sum(1 for r in results if r.status.value == "PASSED")

    # 发布不是可选项：当 MCP 服务器带有 Divine
    # 凭证（DIVINE_API_URL/KEY）时，每次运行都会落到 Web TCM。
    # 发布失败即工具失败 —— 结果绝不能悄悄留在本地。
    publish_summary = "publish skipped — DIVINE_API_URL/KEY not set"
    publish_ok = True
    if publish_session is not None and publish_started:
        pub = publish_session.finish()
        publish_ok = bool(pub.get("published"))
        publish_summary = (
            f"published run {pub.get('runId')}"
            if publish_ok
            else str(pub.get("reason", "incremental publish failed"))
        )
    elif _os.environ.get("DIVINE_API_URL") and _os.environ.get("DIVINE_API_KEY"):
        # 针对不支持增量 ingest 的旧版 API 的兼容回退。
        pub = blackbox_publish_results(**kwargs)
        publish_ok = bool(pub.get("success"))
        publish_summary = str(pub.get("summary"))
    return _envelope(
        passed == len(results) and publish_ok,
        f"{passed}/{len(results)} passed; {publish_summary}",
        data={"results": payload, "publish": publish_summary},
        artifacts=[str(paths.tmp_dir / "blackbox_results.json")],
    )


def blackbox_collect_evidence(**kwargs: Any) -> dict[str, Any]:
    """索引目前产出的所有证据产物。"""
    _, paths = _resolve(**kwargs)
    ev = _evidence_dir(paths)
    shots = sorted(str(p) for p in ev.glob("*.png")) if ev.is_dir() else []
    videos = sorted(str(p) for p in (paths.tmp_dir / "videos").rglob("*.webm"))
    traces = sorted(str(p) for p in paths.tmp_dir.rglob("*.zip"))
    jsons = [
        str(p)
        for p in (
            paths.tmp_dir / "discovery.json",
            paths.tmp_dir / "interaction_graph.json",
            paths.tmp_dir / "blackbox_results.json",
            paths.reports_dir / "blackbox_report.json",
        )
        if p.is_file()
    ]
    return _envelope(
        True,
        f"{len(shots)} screenshot(s), {len(videos)} video(s), {len(jsons)} artifact json(s)",
        data={"screenshots": shots, "videos": videos, "traces": traces, "reports": jsons},
        artifacts=[*shots, *videos, *jsons],
    )


def blackbox_summarize_findings(**kwargs: Any) -> dict[str, Any]:
    """路由图 + 疑似缺陷 + 测试结果，合成一个 JSON 供代理推理。"""
    from divine_lifecycle.blackbox.graph import build_graph
    from divine_lifecycle.blackbox.reporter import summarize, write_report

    _, paths = _resolve(**kwargs)
    discovery = _load_discovery(paths)
    if discovery is None:
        return _envelope(False, "no discovery.json — run blackbox_discover_app first")
    results_path = paths.tmp_dir / "blackbox_results.json"
    results = json.loads(results_path.read_text(encoding="utf-8")) if results_path.is_file() else []
    report = summarize(discovery, graph=build_graph(discovery), test_results=results)
    report_path = write_report(report, paths.reports_dir)
    return _envelope(
        True,
        f"{report['routesDiscovered']} route(s), {len(report['bugCandidates'])} bug candidate(s)",
        data=report,
        artifacts=[report_path],
    )


def bootstrap_project(**kwargs: Any) -> dict[str, Any]:
    """向导式初始化：打开浏览器向导，等用户填写
    目标 URL / 凭证 / 爬取范围 / 可选 PRD，然后把
    divine.config.json 写入项目。阻塞直到提交。"""
    from divine_lifecycle.blackbox.bootstrap import run_bootstrap_wizard

    project_path = str(kwargs.get("project_path", ".") or ".")
    timeout = int(kwargs.get("timeout_sec", 600) or 600)
    result = run_bootstrap_wizard(project_path, timeout_sec=timeout)
    if not result:
        return _envelope(
            False,
            f"setup form was not submitted within {timeout}s",
            errors=["bootstrap timeout — ask the user to rerun and fill the form"],
        )
    return _envelope(
        True,
        f"config saved: {result['configPath']}" + (" (with PRD)" if result.get("prdFile") else ""),
        data=result,
        artifacts=[result["configPath"]],
    )


_PRIO_TO_P = {"High": "P1", "Medium": "P2", "Low": "P3"}


def _build_published_case_payload(
    c: dict[str, Any],
    paths: Paths,
    target_url: str,
) -> dict[str, Any]:
    code = ""
    if c.get("automation_file"):
        fp = paths.test_file(str(c["automation_file"]))
        if fp.is_file():
            code = fp.read_text(encoding="utf-8")
    steps_extracted = extract_steps_from_automation_code(
        code,
        target_url=target_url,
        fallback_steps=c.get("steps", []),
    )
    param_steps, ddt_cols, ddt_rows = build_default_dataset_from_steps(steps_extracted)
    return {
        "sourceRef": c.get("source_ref", "bb:blackbox"),
        "name": c["title"],
        "slug": c["title"],
        "description": c.get("description", ""),
        "source": "MCP",
        "priority": _PRIO_TO_P.get(str(c.get("priority")), "P2"),
        "category": c.get("category", "Blackbox"),
        "tags": ["blackbox"],
        "automationFilePath": c.get("automation_file", ""),
        "automationCode": code,
        "generatedBy": "divine-blackbox",
        "steps": param_steps,
        "datasetSchema": ddt_cols if ddt_cols else None,
        "datasetRows": ddt_rows if ddt_rows else None,
    }


def blackbox_publish_results(**kwargs: Any) -> dict[str, Any]:
    """把黑盒套件 + 最近一次运行（含录像/截图证据）发布到 Divine 服务器，
    使其出现在 Web TCM（Cases + Runs）中。

    需要 ``project_id``（或配置里的 publish.projectId），以及 MCP 服务器
    本来就携带的 ``DIVINE_API_URL``/``DIVINE_API_KEY`` 环境变量。
    """
    import os as _os
    import re as _re

    from divine_lifecycle.retest import rewrite_project_id

    project_id = str(kwargs.pop("project_id", "") or "")
    suite_name = str(kwargs.pop("suite_name", "") or "")
    # 显式 recreate 选项 —— 与生命周期 run 工具保持一致。没有它，
    # 过期绑定会让本次发布失败，而不是新建一个项目。
    recreate = bool(kwargs.pop("recreate_project", False))
    config_path = str(kwargs.get("config_path", "") or "")
    ui, paths = _resolve(**kwargs)
    if config_path:
        from divine_lifecycle.config import load_config

        cfg = load_config(config_path)
        if not project_id:
            project_id = cfg.publish.project_id
        recreate = recreate or cfg.publish.recreate
    # 未配置项目时 → 服务器按从目标 host 派生的 slug 查找或创建项目。
    # 黑盒流水线中发布是强制要求；
    # “还没有项目”不是把结果留在本地的借口。
    host = ui.target_url.split("//")[-1].split("/")[0].removeprefix("www.")
    project_slug = _re.sub(r"[^a-z0-9]+", "-", host.lower()).strip("-")[:64] or "blackbox"
    project_name = host or "Blackbox"
    api_url = _os.environ.get("DIVINE_API_URL", "")
    token = _os.environ.get("DIVINE_API_KEY", "")
    if not api_url or not token:
        return _envelope(False, "DIVINE_API_URL / DIVINE_API_KEY not set")
    from divine_lifecycle.http_client import DivineAPIError, DivineClient

    plan_path = paths.test_plan_json
    if not plan_path.is_file():
        return _envelope(False, "no test plan — run blackbox_generate_playwright_tests first")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    suite = suite_name or f"{ui.target_url.split('//')[-1]} blackbox"

    def _sidecar(case_id: str) -> dict[str, Any]:
        p_ = paths.mode_dir / f"{case_id}.result.json"
        return json.loads(p_.read_text(encoding="utf-8")) if p_.is_file() else {}

    try:
        with DivineClient(api_url, token=token, timeout=180.0) as client:
            # --- 项目绑定闸门（在任何上传/写入之前） ----------- #
            binding: dict[str, Any] = {"status": "first_setup", "action": "will_create_by_slug"}
            if project_id:
                binding = {
                    "status": "unverified",
                    "action": "server_unreachable",
                    "projectId": project_id,
                }
                try:
                    resolved = client.resolve_project(
                        project_id=project_id,
                        project_slug=project_slug,
                        project_name=project_name,
                    )
                except Exception:
                    # 解析端点不可达或是旧版服务器：继续 ——
                    # 发布本身仍会因过期 id 返回 404，而不会写入数据。
                    resolved = None
                if resolved is not None:
                    status = str(resolved.get("status", "missing"))
                    if status == "valid":
                        binding = {
                            "status": "valid",
                            "action": "reused_existing_project",
                            "projectId": project_id,
                        }
                    elif status == "repaired":
                        project_id = str(resolved.get("projectId", ""))
                        binding = {
                            "status": "repaired",
                            "action": "rebound_by_" + str(resolved.get("matchedBy", "match")),
                            "projectId": project_id,
                        }
                        if config_path:
                            rewrite_project_id(Path(config_path), project_id)
                    elif recreate:
                        binding = {
                            "status": "recreate_requested",
                            "action": "will_recreate_by_slug",
                        }
                        project_id = ""  # 服务器稍后按 slug 查找或创建
                    else:
                        return _envelope(
                            False,
                            f"stale project binding: projectId '{project_id}' not found in "
                            "the workspace and no unambiguous project matched — nothing "
                            "was published",
                            data={
                                "projectBinding": {
                                    "status": "missing",
                                    "action": "fail",
                                    "projectId": project_id,
                                    "candidates": resolved.get("candidates", []),
                                }
                            },
                            errors=[
                                "fix publish.projectId (or the project_id argument), or "
                                "re-run with recreate_project=true to create a new project"
                            ],
                        )

            # 上传/写入之前的证据闸门：若旁车文件指向的
            # 截图已被删除，就会发布一次 Evidence 列为空的
            # 运行，并把每个用例的 last_run_id 挪到它上面。此时应当重跑。
            gone = sum(_missing_screenshots(_sidecar(str(c["id"])).get("steps", [])) for c in plan)
            if gone:
                return _envelope(
                    False,
                    f"{gone} step screenshot(s) referenced by the result sidecars no longer "
                    "exist — nothing was published",
                    errors=[
                        "re-run blackbox_run_playwright_tests (it publishes with evidence) "
                        "before publishing from sidecars"
                    ],
                )

            committed_scratch: list[str] = []

            def _up(path: str, mime: str) -> str:
                try:
                    url = client.upload_file(path, content_type=mime)
                except Exception:
                    return ""
                committed_scratch.append(path)
                return url

            cases_payload: list[dict[str, Any]] = []
            results_payload: list[dict[str, Any]] = []
            cases_payload = [_build_published_case_payload(c, paths, ui.target_url) for c in plan]
            for c in plan:
                side = _sidecar(str(c["id"]))
                if not side:
                    continue
                video = side.get("video") or ""
                artifacts: list[dict[str, Any]] = []
                if video and Path(video).is_file():
                    vsize = Path(video).stat().st_size  # 在 _up 可能删除它之前
                    artifacts.append(
                        {
                            "kind": "VIDEO",
                            "url": _up(video, "video/webm") or Path(video).resolve().as_uri(),
                            "mimeType": "video/webm",
                            "sizeBytes": vsize,
                        }
                    )
                results_payload.append(
                    {
                        "name": c["title"],
                        "slug": c["title"],
                        "sourceRef": c.get("source_ref", ""),
                        "outcome": str(side.get("status", "PASSED")),
                        "durationMs": 0,
                        "error": str(side.get("error", "")),
                        "steps": _result_steps_payload(side.get("steps", []), _up),
                        "artifacts": artifacts,
                    }
                )
            imported = client.bulk_import_cases(
                project_id=project_id,
                # 仅在没有校验通过的 id 时才回退到 slug —— 显式 id
                # 绝不能悄悄降级成查找或创建。
                project_slug="" if project_id else project_slug,
                project_name="" if project_id else project_name,
                suite_name=suite,
                mode="frontend",
                cases=cases_payload,
                # 当前代次 = 套件的存活集合；空载荷
                # （什么都没生成）不得把整个套件标记为过期。
                mark_stale=bool(cases_payload),
            )
            resolved_id = str(imported.get("projectId", "") or "") or project_id
            run = client.ingest_run(
                project_id=resolved_id,
                project_slug="" if resolved_id else project_slug,
                project_name="" if resolved_id else project_name,
                suite_name=suite,
                name=f"{suite} run",
                results=results_payload,
            )
            # blob 与结果行此时都已持久化。在
            # ingest 提交前删除，会把一次短暂的 DB 故障变成证据丢失。
            for scratch in committed_scratch:
                with suppress(OSError):
                    Path(scratch).unlink(missing_ok=True)
    except DivineAPIError as exc:
        return _envelope(False, f"publish failed: {exc}", errors=[str(exc)])
    # 基于 slug 的发布创建（或找到）了项目 —— 固定其 id，使下一次
    # 黑盒发布成为显式 id 的重测，而不是重建。
    if config_path and resolved_id and binding["status"] in ("first_setup", "recreate_requested"):
        rewrite_project_id(Path(config_path), resolved_id)
    return _envelope(
        True,
        f"published: {len(imported.get('imported', []))} case(s), run {run.get('runId')}",
        data={
            "imported": imported,
            "run": run,
            "projectBinding": {**binding, "projectId": resolved_id},
            "staleCases": imported.get("stale", []),
        },
    )


# 需要驱动真实浏览器的工具（依赖 Playwright 包 + Chromium）。
# bootstrap_project 在用户自己的浏览器里打开本地 HTTP 向导，而
# graph/generate/publish/summarize 只读取已保存的 JSON —— 都不需要
# Playwright，因此不加闸门。
_BROWSER_DRIVING = frozenset(
    {
        "blackbox_discover_app",
        "blackbox_detect_login",
        "blackbox_perform_login",
        "blackbox_crawl_routes",
        "blackbox_analyze_page",
        "blackbox_handle_gateway",
        "blackbox_run_playwright_tests",
    }
)


def _guard_browser(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """浏览器工具运行前先准备 Playwright + Chromium；失败时返回一个
    清晰的信封，而不是让裸 ImportError 把工具打崩
    （也就是“有时没有任何输出”的症状）。"""

    @functools.wraps(fn)
    def wrapper(**kwargs: Any) -> dict[str, Any]:
        status = ensure_browser()
        if not status.ready:
            return _envelope(
                False,
                f"browser runtime unavailable: {status.detail}",
                errors=[status.detail],
            )
        return fn(**kwargs)

    return wrapper


_RAW_BLACKBOX_TOOLS = {
    "blackbox_publish_results": blackbox_publish_results,
    "bootstrap_project": bootstrap_project,
    "blackbox_discover_app": blackbox_discover_app,
    "blackbox_detect_login": blackbox_detect_login,
    "blackbox_perform_login": blackbox_perform_login,
    "blackbox_crawl_routes": blackbox_crawl_routes,
    "blackbox_analyze_page": blackbox_analyze_page,
    "blackbox_build_interaction_graph": blackbox_build_interaction_graph,
    "blackbox_generate_playwright_tests": blackbox_generate_playwright_tests,
    "blackbox_run_playwright_tests": blackbox_run_playwright_tests,
    "blackbox_collect_evidence": blackbox_collect_evidence,
    "blackbox_summarize_findings": blackbox_summarize_findings,
    "blackbox_handle_gateway": blackbox_handle_gateway,
}

BLACKBOX_TOOLS = {
    name: (_guard_browser(fn) if name in _BROWSER_DRIVING else fn)
    for name, fn in _RAW_BLACKBOX_TOOLS.items()
}

__all__ = ["BLACKBOX_TOOLS", *_RAW_BLACKBOX_TOOLS.keys()]
