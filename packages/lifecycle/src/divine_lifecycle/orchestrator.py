"""生命周期编排器 —— analyze → generate → start → wait → run → report 循环。

它同时是 ``divine test`` CLI 与 MCP 生命周期工具背后唯一的“大脑”。端到端都是
确定性的（ZERO 档）；LLM 增强之后可以叠在分析/PRD 之上，而不改变这条控制流。
"""

from __future__ import annotations

import datetime
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from divine_lifecycle import pydeps
from divine_lifecycle.analyzers.express import analyze_express
from divine_lifecycle.analyzers.react import analyze_react
from divine_lifecycle.enrich import enrich_plan, resolve_client
from divine_lifecycle.exporters.backend import export_backend_tests
from divine_lifecycle.exporters.frontend import export_frontend_tests
from divine_lifecycle.frontend_runtime import ensure_browser
from divine_lifecycle.models import (
    CodeSummary,
    Mode,
    PlanCase,
    RunSummary,
    TestOutcome,
    TestResult,
)
from divine_lifecycle.paths import Paths, build_paths
from divine_lifecycle.plan import generate_backend_plan
from divine_lifecycle.plan_frontend import generate_frontend_plan
from divine_lifecycle.prd import build_prd
from divine_lifecycle.process import ManagedProcess, ProcessManager
from divine_lifecycle.publish import PublishSession, publish_results
from divine_lifecycle.readiness import Readiness, wait_until_ready
from divine_lifecycle.report import write_all_reports
from divine_lifecycle.retest import (
    BindingResult,
    build_fingerprint,
    can_reuse_generated,
    classify_results,
    diff_fingerprint,
    load_change_report,
    load_codegen_meta,
    load_snapshot,
    reconcile_codegen,
    resolve_binding,
    save_snapshot,
)
from divine_lifecycle.runner import run_tests
from divine_lifecycle.serialize import (
    code_summary_to_json,
    plan_to_json,
    prd_to_json,
    results_to_json,
)
from divine_lifecycle.strategy import apply_strategy
from divine_lifecycle.tcm import sync_tcm

if TYPE_CHECKING:
    from collections.abc import Iterable

    from divine_lifecycle.config import Config, DependencyConfig


_MAX_DEPENDENCY_WORKERS = 4


@dataclass
class LifecycleResult:
    success: bool
    summary: str
    run: RunSummary | None
    artifacts: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    # 重测遥测：模式、项目绑定、变更检测、生成代码
    # 状态、失败分类、后续动作。原样呈现在
    # MCP 信封里，使代理能推断重测为何如此表现。
    retest: dict[str, object] = field(default_factory=dict)


def _publish_step(pub: dict[str, object]) -> str:
    if pub.get("published"):
        return (
            f"published to Divine: run {pub.get('runId')} ({pub.get('imported')} cases imported)"
        )
    return f"publish skipped — {pub.get('reason')}"


def _record_publish(pub: dict[str, object], steps: list[str], errors: list[str]) -> None:
    """发布失败绝不使运行失败，但必须足够显眼：代理只读信封的 ``errors``，
    因此只在步骤里写一句备注实际上等于沉默。"""
    msg = _publish_step(pub)
    steps.append(msg)
    if not pub.get("published"):
        errors.append(msg)


def _today() -> str:
    return datetime.date.today().isoformat()


def _now_iso() -> str:
    return (
        datetime.datetime.now(datetime.UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _analyze(config: Config) -> CodeSummary:
    if config.mode is Mode.BACKEND:
        if config.analysis_source == "openapi":
            from divine_lifecycle.analyzers.openapi import analyze_openapi, load_spec

            spec = load_spec(
                url=config.openapi_url, file=config.openapi_file, base_url=config.base_url
            )
            return analyze_openapi(spec, config.project_name)
        if config.analysis_source == "postman":
            from divine_lifecycle.analyzers.postman import analyze_postman, load_collection

            return analyze_postman(load_collection(config.postman_file), config.project_name)
        return analyze_express(config.project_path, config.project_name)
    return analyze_react(config.project_path, config.project_name)


def _plan(config: Config, summary: CodeSummary) -> list[PlanCase]:
    if config.mode is Mode.BACKEND:
        return generate_backend_plan(summary)
    return generate_frontend_plan(summary, config)


def _export(
    config: Config,
    cases: list[PlanCase],
    summary: CodeSummary,
    paths: Paths,
    *,
    llm: object | None = None,
    dom_context: str = "",
) -> list[PlanCase]:
    if config.mode is Mode.BACKEND:
        return export_backend_tests(cases, summary, config, paths)
    return export_frontend_tests(cases, summary, config, paths, llm=llm, dom_context=dom_context)


def _is_crawl(config: Config) -> bool:
    """爬取式发现需要应用在线，因此生成推迟到目标就绪之后
    （与 repo/openapi 不同，它们在启动前就分析）。"""
    return config.mode is Mode.FRONTEND and config.analysis_source == "crawl"


def _is_blackbox(config: Config) -> bool:
    """黑盒 DOM 引擎（无仓库、无 LLM）—— 同样推迟到应用启动之后。"""
    return config.mode is Mode.FRONTEND and config.analysis_source == "blackbox"


# 已发现元素的稳定身份字段 —— 刻意排除
# 易变数据（截图路径、动态可见文本），使对未变更应用的
# 重测不会被误报成 UI 变更。
_ELEMENT_ID_FIELDS = (
    "kind",
    "testid",
    "role",
    "name",
    "label",
    "placeholder",
    "dom_id",
    "css",
    "input_type",
)


def _crawl_elements(crawl: object | None) -> dict[str, object] | None:
    """来自实时 DOM 爬取的、按路由的交互元素身份。

    为选择器级变更检测（``selector_changed``）提供输入。没有跑爬取时返回 None
    （repo 分析的运行没有元素捕获）。"""
    if crawl is None:
        return None
    page_elements = getattr(crawl, "page_elements", None)
    page_testids = getattr(crawl, "page_testids", None)
    pe = page_elements if isinstance(page_elements, dict) else {}
    pt = page_testids if isinstance(page_testids, dict) else {}
    if not pe and not pt:
        return None
    routes = list(set(pe) | set(pt))
    routes.sort()
    return {str(route): {"elements": pe.get(route), "testids": pt.get(route)} for route in routes}


def _element_identity(element: object, *, with_text: bool = False) -> dict[str, object]:
    identity: dict[str, object] = {
        field: getattr(element, field, "") for field in _ELEMENT_ID_FIELDS
    }
    if with_text:
        identity["text"] = getattr(element, "text", "")
    return identity


def _element_identities(
    elements: Iterable[object], *, with_text: bool = False
) -> list[dict[str, object]]:
    return [_element_identity(element, with_text=with_text) for element in elements]


def _discovery_elements(pages: list[object]) -> dict[str, object]:
    """来自黑盒发现的、按路由的元素身份（用途与 :func:`_crawl_elements` 相同，
    数据来源形状不同）。"""

    out: dict[str, object] = {}
    for p in pages:
        out[str(getattr(p, "route", ""))] = {
            "inputs": _element_identities(getattr(p, "inputs", [])),
            "buttons": _element_identities(getattr(p, "buttons", []), with_text=True),
            "links": _element_identities(getattr(p, "links", [])),
            "hasTable": getattr(p, "has_table", False),
            "hasForm": getattr(p, "has_form", False),
            "hasModal": getattr(p, "has_modal", False),
            "rowLocator": getattr(p, "row_locator", ""),
        }
    return out


def _start_dependency(
    dep: DependencyConfig,
) -> tuple[DependencyConfig, ProcessManager, ManagedProcess, Readiness]:
    manager = ProcessManager()
    managed = manager.start(dep.start_command, dep.cwd, dep.env)
    verdict = wait_until_ready(
        dep.ready_url,
        "localhost",
        dep.port,
        dep.ready_timeout_sec,
        log_reader=managed.log_text,
        ready_log_pattern=dep.ready_log_pattern,
    )
    return dep, manager, managed, verdict


def _start_dependencies(
    dependencies: list[DependencyConfig],
) -> list[tuple[DependencyConfig, ProcessManager, ManagedProcess, Readiness]]:
    if not dependencies:
        return []
    workers = min(len(dependencies), _MAX_DEPENDENCY_WORKERS)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        return list(executor.map(_start_dependency, dependencies))


def _dependency_managers(
    started: list[tuple[DependencyConfig, ProcessManager, ManagedProcess, Readiness]],
) -> list[tuple[DependencyConfig, ProcessManager]]:
    return [(dep, manager) for dep, manager, _managed, _verdict in started]


def _classification_summary(classifications: dict[str, str]) -> str:
    ordered = list(classifications.items())
    ordered.sort()
    return ", ".join(f"{test_id}={kind}" for test_id, kind in ordered)


def generate_only(
    config: Config,
    summary: CodeSummary | None = None,
    *,
    crawl: object | None = None,
) -> tuple[CodeSummary, list[PlanCase], Paths]:
    """执行 analyze → PRD → plan → export 并写出产物（不执行）。

    ``summary`` 可以是预先算好的（例如应用起来后已经跑过的实时 DOM 爬取）；
    否则在这里现场分析。``crawl`` 是可选的 :class:`CrawlResult`，它的 DOM 摘要
    为没有 data-testid 约定的应用驱动 LLM 代码生成。
    """
    paths = build_paths(config.output_dir, config.mode)
    paths.ensure()
    if summary is None:
        summary = _analyze(config)
    prd = build_prd(summary, _today(), config.project_name)
    cases = _plan(config, summary)
    client = resolve_client(config)
    cases = enrich_plan(summary, cases, config, client)
    strategy = apply_strategy(config, summary, cases)
    # 即使关闭增强，LLM 代码生成也需要客户端 ——
    # 除非 codegen 被固定为 deterministic，否则直接解析远程桥。
    codegen_llm = client
    if codegen_llm is None and config.mode is Mode.FRONTEND and config.codegen != "deterministic":
        from divine_lifecycle.llm_bridge import resolve_llm

        codegen_llm = resolve_llm(config)
    from divine_lifecycle.llm_bridge import build_dom_context

    dom_context = build_dom_context(crawl, summary)  # type: ignore[arg-type]

    # --- retest：变更检测 + 生成代码复用 -------------------- #
    import hashlib

    fingerprint = build_fingerprint(summary, cases, _crawl_elements(crawl))
    change_report = diff_fingerprint(load_snapshot(paths), fingerprint)
    dom_digest = hashlib.sha256(dom_context.encode("utf-8")).hexdigest()[:16]
    meta_prev = load_codegen_meta(paths)
    reuse = (
        not change_report["first"]
        and not change_report["changed"]
        and can_reuse_generated(cases, paths, meta_prev, dom_digest, config.codegen)
    )
    export_error = ""
    stash: dict[str, str] = {}
    if not reuse:
        # 先暂存当前文件，使重生成绝不悄悄破坏已评审的代码：
        # 变更的文件归档到 history/，重生成失败则整体回滚。
        for entry in meta_prev.values():
            fname = str(entry.get("file", ""))
            fp = paths.test_file(fname) if fname else None
            if fp is not None and fp.is_file():
                stash[fname] = fp.read_text(encoding="utf-8")
        try:
            cases = _export(config, cases, summary, paths, llm=codegen_llm, dom_context=dom_context)
        except Exception as exc:  # 重生成失败 → 保留旧代码，标记 needs_review
            export_error = f"{type(exc).__name__}: {exc}"
            for fname, content in stash.items():
                paths.test_file(fname).write_text(content, encoding="utf-8")
            for c in cases:
                prev_entry = meta_prev.get(c.title)
                if prev_entry:
                    c.automation_file = str(prev_entry.get("file", ""))
    _meta, gen_counts = reconcile_codegen(
        cases,
        paths,
        meta_prev,
        stash,
        dom_digest,
        config.codegen,
        reused=reuse,
        export_error=export_error,
    )
    save_snapshot(paths, fingerprint)
    from divine_lifecycle.llm_bridge import describe_llm_source

    (paths.tmp_dir / "change_report.json").write_text(
        json.dumps(
            {
                "changeDetection": change_report,
                "generatedCode": gen_counts,
                **describe_llm_source(codegen_llm),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    paths.code_summary_json.write_text(json.dumps(code_summary_to_json(summary), indent=2), "utf-8")
    paths.prd_json.write_text(json.dumps(prd_to_json(prd), indent=2), encoding="utf-8")
    paths.test_plan_json.write_text(json.dumps(plan_to_json(cases), indent=2), encoding="utf-8")
    paths.test_strategy_json.write_text(json.dumps(strategy, indent=2), encoding="utf-8")
    paths.config_snapshot_json.write_text(_config_snapshot(config), encoding="utf-8")
    return summary, cases, paths


def _config_snapshot(config: Config) -> str:
    return json.dumps(
        {
            "mode": config.mode.value,
            "scope": config.scope,
            "projectName": config.project_name,
            "projectPath": str(config.project_path),
            "baseUrl": config.base_url,
            "apiBasePath": config.api_base_path,
            "readyPath": config.ready_path,
            "port": config.port,
            "autostart": config.server.autostart,
            "startCommand": config.server.start_command,
            "testIds": config.test_ids,
            "testing": {
                "approach": config.testing.approach,
                "level": config.testing.level.value,
                "framework": config.testing.framework,
                "command": config.testing.command,
                "coverageFile": config.testing.coverage_file,
            },
        },
        indent=2,
    )


def _blackbox_generate(config: Config) -> tuple[CodeSummary, list[PlanCase], Paths, list[str]]:
    """黑盒路径：发现实时应用 → 图 → 确定性测试。

    把 discovery.json / interaction_graph.json / blackbox_report.json 写在其它
    运行产物旁边，便于 MCP 工具与 LLM 消费方直接取用。
    """
    import json as _json

    from divine_lifecycle.blackbox.crawler import discover
    from divine_lifecycle.blackbox.generator import export_blackbox_tests
    from divine_lifecycle.blackbox.graph import build_graph
    from divine_lifecycle.blackbox.models import BlackboxUiConfig
    from divine_lifecycle.blackbox.reporter import summarize, write_report
    from divine_lifecycle.models import Page

    ui = config.ui if isinstance(config.ui, BlackboxUiConfig) else BlackboxUiConfig()
    if not ui.target_url:
        ui.target_url = config.base_url
    if not ui.auth.username:
        ui.auth.username = config.auth.username
        ui.auth.password = config.auth.password

    paths = build_paths(config.output_dir, config.mode)
    paths.ensure()
    evidence_dir = paths.tmp_dir / "blackbox"

    discovery = discover(ui, evidence_dir)
    steps = [
        f"blackbox: discovered {len(discovery.pages)} route(s); "
        f"login {'detected' if discovery.login else 'not found'}"
        + (", login OK" if discovery.login_probe.success else ""),
    ]
    graph = build_graph(discovery)
    (paths.tmp_dir / "discovery.json").write_text(
        _json.dumps(discovery.to_json(), indent=2), encoding="utf-8"
    )
    (paths.tmp_dir / "interaction_graph.json").write_text(
        _json.dumps(graph, indent=2), encoding="utf-8"
    )
    write_report(summarize(discovery, graph=graph), paths.reports_dir)

    prd_context = ""
    llm = None
    if config.prd_file:
        from divine_lifecycle.blackbox.prd_ingest import load_prd
        from divine_lifecycle.llm_bridge import resolve_llm

        prd_doc = load_prd(config.prd_file)
        (paths.tmp_dir / "prd_ingest.json").write_text(
            _json.dumps(prd_doc.to_json(), indent=2), encoding="utf-8"
        )
        prd_context = prd_doc.as_prompt_context()
        llm = resolve_llm(config)
        steps.append(
            f"prd: ingested '{prd_doc.title or config.prd_file}' "
            f"({len(prd_doc.requirements)} requirement(s)); "
            f"LLM bridge {'available' if llm else 'unavailable — deterministic only'}"
        )
    cases = export_blackbox_tests(discovery, ui, paths, llm=llm, prd_context=prd_context)
    steps.append(f"blackbox: generated {len(cases)} test case(s)")

    summary = CodeSummary(
        project_name=config.project_name,
        mode=Mode.FRONTEND,
        tech_stack=["Web", "blackbox"],
        pages=[
            Page(route=p.route, name=p.pattern, protected=p.protected, source_file="blackbox")
            for p in discovery.pages
        ],
        features=[p.pattern for p in discovery.pages],
        auth_flow=(
            "Login form discovered via blackbox DOM heuristics."
            if discovery.login
            else "No login form found."
        ),
    )
    strategy = apply_strategy(config, summary, cases)
    # 黑盒路径的重测变更检测（确定性代码生成，所以
    # 代码复用只是哈希记账 —— 跳过没有任何 LLM 成本）。
    fingerprint = build_fingerprint(summary, cases, _discovery_elements(list(discovery.pages)))
    change_report = diff_fingerprint(load_snapshot(paths), fingerprint)
    _meta, gen_counts = reconcile_codegen(
        cases, paths, load_codegen_meta(paths), {}, "", "blackbox"
    )
    save_snapshot(paths, fingerprint)
    (paths.tmp_dir / "change_report.json").write_text(
        _json.dumps({"changeDetection": change_report, "generatedCode": gen_counts}, indent=2),
        encoding="utf-8",
    )

    paths.code_summary_json.write_text(
        _json.dumps(code_summary_to_json(summary), indent=2), encoding="utf-8"
    )
    paths.test_plan_json.write_text(_json.dumps(plan_to_json(cases), indent=2), encoding="utf-8")
    paths.test_strategy_json.write_text(_json.dumps(strategy, indent=2), encoding="utf-8")
    paths.config_snapshot_json.write_text(_config_snapshot(config), encoding="utf-8")
    return summary, cases, paths, steps


_RUN_MODE = {
    "local_only": "local_only",
    "first_setup": "first_test",
    "recreate_requested": "recreate",
    "valid": "retest",
    "repaired": "retest",
    "unverified": "retest",
    "missing": "blocked",
}


def _build_retest(
    binding: BindingResult,
    report: dict[str, object],
    classifications: dict[str, str],
    pub: dict[str, object],
) -> dict[str, object]:
    cd = report.get("changeDetection")
    gc = report.get("generatedCode")
    cd = cd if isinstance(cd, dict) else {}
    gc = gc if isinstance(gc, dict) else {}
    mode = _RUN_MODE.get(binding.status, "retest")
    if mode == "retest" and cd.get("first"):
        mode = "first_test"  # 绑定有效，但本机此前从未生成过
    kinds = sorted(set(classifications.values()))
    stale_raw = pub.get("stale")
    stale = stale_raw if isinstance(stale_raw, list) else []

    next_actions: list[str] = []
    if binding.status == "missing":
        next_actions.append(
            "Fix publish.projectId in divine.config.json (see candidates), or set "
            "publish.recreateProject=true / re-run with recreate_project to create a new project."
        )
    if stale:
        next_actions.append(f"Review {len(stale)} STALE test case(s) in the TCM: {stale}")
    if kinds:
        next_actions.append("Inspect classified failures: " + ", ".join(kinds))
    if gc.get("needs_review"):
        next_actions.append(
            "Code regeneration failed — prior automation kept; see codegen_meta.json (needs_review)."
        )
    if not next_actions:
        next_actions.append("No action needed — binding resolved and results recorded.")

    return {
        "mode": mode,
        "projectBinding": binding.to_json(),
        "changeDetection": cd,
        "generatedCode": gc,
        "failureClassification": kinds,
        "testCases": {
            "created": pub.get("created", 0),
            "reused": pub.get("reused", 0),
            "stale": len(stale),
        },
        "testRun": {
            "created": bool(pub.get("published")),
            "runId": pub.get("runId"),
            "status": pub.get("runStatus"),
        },
        "published": bool(pub.get("published")),
        "publishReason": str(pub.get("reason", "")),
        "nextActions": next_actions,
    }


def run_lifecycle(config: Config) -> LifecycleResult:
    from divine_lifecycle.models import TestingApproach
    from divine_lifecycle.strategy import resolve_approach

    if resolve_approach(config) is TestingApproach.WHITE_BOX:
        return _run_whitebox_lifecycle(config)

    steps: list[str] = []
    errors: list[str] = []

    # 项目绑定优先：过期且无法修复的绑定必须在
    # 任何生成、执行或服务端写入之前显式失败。
    binding = resolve_binding(config, recreate=config.publish.recreate)
    steps.append(f"project binding: {binding.status} ({binding.action})")
    if binding.detail:
        steps.append(f"binding detail: {binding.detail}")
    if binding.blocks_publish:
        errors.append(binding.detail)
        pub: dict[str, object] = {"published": False, "reason": binding.detail, "blocked": True}
        return LifecycleResult(
            success=False,
            summary=(
                "FAILED — project binding is stale (projectId not found) and could not be "
                "repaired. Nothing was generated, executed, or published."
            ),
            run=None,
            errors=errors,
            steps=steps,
            retest=_build_retest(binding, {}, {}, pub),
        )

    crawl_mode = _is_crawl(config) or _is_blackbox(config)
    summary_code: CodeSummary | None
    if crawl_mode:
        # 发现需要应用在线 —— analyze/generate 推迟到就绪之后。
        paths = build_paths(config.output_dir, config.mode)
        paths.ensure()
        summary_code = None
        cases: list[PlanCase] = []
        steps.append("crawl mode: discovery deferred until target is ready")
    else:
        summary_code, cases, paths = generate_only(config)
        steps.append(f"analyzed {config.mode.value}: {_count_label(summary_code)}")
        steps.append(f"generated {len(cases)} test case(s) + runnable files")

    pm = ProcessManager()
    dep_managers: list[tuple[DependencyConfig, ProcessManager]] = []
    server_started = False
    ready_detail = "autostart disabled — assuming target already running"
    is_ready = True
    startup_tail = ""

    host = "localhost"
    ready_url = config.base_url.rstrip("/") + "/" + config.ready_path.lstrip("/")

    def _finish_fail(detail: str) -> LifecycleResult:
        errors.append(f"not ready: {detail}")
        kind = "dependency_not_ready" if detail.startswith("dependency") else "target_not_ready"
        run_failed = _empty_run(config, summary_code, server_started, False, detail, startup_tail)
        _finalize(config, cases, run_failed, paths)
        fail_pub: dict[str, object] = {"published": False, "reason": "run aborted before tests"}
        if config.publish.enabled:
            fail_pub = publish_results(config, run_failed, cases, paths, binding=binding)
            _record_publish(fail_pub, steps, errors)
        return LifecycleResult(
            success=False,
            summary=f"FAILED — {detail}",
            run=run_failed,
            artifacts=_artifact_list(paths),
            errors=errors,
            steps=steps,
            retest=_build_retest(binding, load_change_report(paths), {"readiness": kind}, fail_pub),
        )

    try:
        # 1) 启动依赖服务（例如前端运行所需的后端）
        started_dependencies = _start_dependencies(config.dependencies)
        dep_managers.extend(_dependency_managers(started_dependencies))
        for dep, _dpm, dmanaged, dverdict in started_dependencies:
            steps.append(
                f"started dependency '{dep.name}': {dep.start_command} (pid {dmanaged.popen.pid})"
            )
            if not dverdict.ready:
                return _finish_fail(f"dependency '{dep.name}' not ready: {dverdict.detail}")
            steps.append(
                f"dependency '{dep.name}' ready: {dverdict.strategy} ({dverdict.waited_ms} ms)"
            )

        # 2) 启动主目标（或等待已在运行的实例）
        if config.server.autostart:
            cwd = (config.project_path / config.server.cwd).resolve()
            managed = pm.start(config.server.start_command, cwd, config.server.env)
            server_started = True
            steps.append(f"started target: {config.server.start_command} (pid {managed.popen.pid})")
            verdict = wait_until_ready(
                ready_url,
                host,
                config.port,
                config.server.ready_timeout_sec,
                log_reader=managed.log_text,
                ready_log_pattern=config.server.ready_log_pattern,
            )
            is_ready = verdict.ready
            ready_detail = f"{verdict.strategy}: {verdict.detail} ({verdict.waited_ms} ms)"
            startup_tail = managed.tail(40)
            steps.append(f"readiness: {ready_detail}")
        else:
            verdict = wait_until_ready(
                ready_url, host, config.port, config.server.ready_timeout_sec
            )
            is_ready = verdict.ready
            ready_detail = f"{verdict.strategy}: {verdict.detail} ({verdict.waited_ms} ms)"
            steps.append(f"readiness (no autostart): {ready_detail}")

        if not is_ready:
            return _finish_fail(f"target never became ready ({ready_detail})")

        # 3) 确保 Divine 自己的测试运行时已就绪 —— 用户只跑
        # 应用，从不 `pip install`。前端需要 playwright + Chromium；
        # 生成的后端测试导入 `requests`（exporters/backend.py）。
        if config.mode is Mode.FRONTEND:
            browser = ensure_browser()
            steps.append(f"browser: {browser.detail}")
            if not browser.ready:
                return _finish_fail(f"browser unavailable: {browser.detail}")
        else:
            http = pydeps.ensure("requests")
            steps.append(f"http client: {http.detail}")
            if not http.ready:
                return _finish_fail(f"http client unavailable: {http.detail}")

        # 4) crawl/blackbox 模式：应用已启动 —— 经实时 DOM 发现，然后生成。
        if _is_blackbox(config):
            summary_code, cases, paths, bb_steps = _blackbox_generate(config)
            steps.extend(bb_steps)
        elif crawl_mode:
            from divine_lifecycle.analyzers.crawl import analyze_crawl

            crawl = analyze_crawl(config.base_url, config.auth.username, config.auth.password)
            steps.append(
                f"crawled {len(crawl.summary.pages)} page(s); "
                f"login {'found' if crawl.login.email else 'not found'}"
            )
            summary_code, cases, paths = generate_only(config, crawl.summary, crawl=crawl)
            steps.append(f"generated {len(cases)} test case(s) from crawl")

        stream_session: PublishSession | None = None
        stream_started = False
        stream_api_changed = False
        if config.publish.enabled:
            stream_session = PublishSession(config, cases, paths, binding=binding)
            started = stream_session.start()
            stream_started = bool(started.get("started"))
            if stream_started:
                steps.append(
                    f"publish started: {started.get('imported')} case(s), "
                    f"run {started.get('runId')}"
                )
                early_report = load_change_report(paths)
                early_change = early_report.get("changeDetection")
                stream_api_changed = (
                    bool(early_change.get("apiChanged"))
                    if isinstance(early_change, dict)
                    else False
                )
            else:
                msg = f"incremental publish unavailable — {started.get('reason', 'unknown')}"
                steps.append(msg)
                errors.append(msg)

        def _publish_one(result: TestResult) -> None:
            if stream_session is None or not stream_started:
                return
            result_kinds = classify_results([result], config.mode, api_changed=stream_api_changed)
            stream_session.append(
                result,
                classification=result_kinds.get(result.test_id, ""),
            )

        results = run_tests(
            cases,
            paths.mode_dir,
            selected_ids=config.test_ids or None,
            timeout_sec=120,
            on_result=_publish_one,
            env={
                "DIVINE_TARGET_BASE_URL": config.base_url,
                "DIVINE_TARGET_API_URL": config.api_url,
                "DIVINE_TEST_USERNAME": config.auth.username,
                "DIVINE_TEST_PASSWORD": config.auth.password,
            },
        )
        steps.append(f"executed {len(results)} test(s)")
    finally:
        if server_started:
            pm.stop(config.server.stop_grace_sec)
            steps.append("stopped target server")
        for dep, dpm in reversed(dep_managers):
            dpm.stop(dep.stop_grace_sec)
            steps.append(f"stopped dependency '{dep.name}'")

    run = _build_run(config, summary_code, results, server_started, ready_detail, startup_tail)
    _finalize(config, cases, run, paths)

    report = load_change_report(paths)
    cd = report.get("changeDetection")
    api_changed = bool(cd.get("apiChanged")) if isinstance(cd, dict) else False
    classifications = classify_results(run.results, config.mode, api_changed=api_changed)
    if classifications:
        steps.append("failure classification: " + _classification_summary(classifications))

    pub2: dict[str, object] = {"published": False, "reason": "publish disabled"}
    if config.publish.enabled:
        if stream_session is not None and stream_started:
            pub2 = stream_session.finish(coverage=run.coverage)
        else:
            # 启动可能在还没有任何结果时就失败（旧版服务器、短暂
            # 中断）。一次兼容性重试保留增量 ingest 之前的行为，
            # 且不影响正常的逐测试路径。
            pub2 = publish_results(
                config, run, cases, paths, binding=binding, classifications=classifications
            )
        _record_publish(pub2, steps, errors)

    ok = run.failed == 0 and run.errored == 0
    verb = "PASSED" if ok else "FAILED"
    return LifecycleResult(
        success=ok,
        summary=(
            f"{verb} — {run.passed}/{run.total} passed "
            f"({run.failed} failed, {run.skipped} skipped) in {run.duration_ms} ms"
        ),
        run=run,
        artifacts=_artifact_list(paths),
        errors=errors,
        steps=steps,
        retest=_build_retest(binding, report, classifications, pub2),
    )


def _run_whitebox_lifecycle(config: Config) -> LifecycleResult:
    from divine_lifecycle.whitebox import execute

    binding = resolve_binding(config, recreate=config.publish.recreate)
    if binding.blocks_publish:
        return LifecycleResult(
            success=False,
            summary="FAILED — project binding is stale; white-box run was not started.",
            run=None,
            errors=[binding.detail],
            steps=[f"project binding: {binding.status} ({binding.action})"],
        )
    try:
        _summary, cases, run, paths = execute(config)
    except (OSError, RuntimeError, ValueError) as exc:
        return LifecycleResult(
            success=False,
            summary=f"FAILED — white-box provider error: {exc}",
            run=None,
            errors=[str(exc)],
            steps=["white-box discovery failed"],
        )
    errors: list[str] = []
    steps = [
        f"white-box: generated {len(cases)} case(s)",
        f"white-box: executed {run.total} case(s)",
    ]
    pub: dict[str, object] = {"published": False, "reason": "publish disabled"}
    if config.publish.enabled:
        pub = publish_results(config, run, cases, paths, binding=binding)
        _record_publish(pub, steps, errors)
    ok = run.failed == 0 and run.errored == 0 and run.total > 0
    return LifecycleResult(
        success=ok,
        summary=(
            f"{'PASSED' if ok else 'FAILED'} — {run.passed}/{run.total} white-box "
            f"case(s) passed in {run.duration_ms} ms"
        ),
        run=run,
        artifacts=_artifact_list(paths),
        errors=errors,
        steps=steps,
        retest={"publish": pub, "testingApproach": "WHITE_BOX"},
    )


def _finalize(config: Config, cases: list[PlanCase], run: RunSummary, paths: Paths) -> None:
    paths.test_results_json.write_text(
        json.dumps(results_to_json(run.results), indent=2), encoding="utf-8"
    )
    write_all_reports(run, paths, _today())
    sync_tcm(cases, run, paths, config.mode, _now_iso())


def _build_run(
    config: Config,
    summary_code: CodeSummary | None,
    results: list[TestResult],
    server_started: bool,
    ready_detail: str,
    startup_tail: str,
) -> RunSummary:
    passed = sum(1 for r in results if r.status is TestOutcome.PASSED)
    failed = sum(1 for r in results if r.status is TestOutcome.FAILED)
    skipped = sum(1 for r in results if r.status is TestOutcome.SKIPPED)
    errored = sum(1 for r in results if r.status is TestOutcome.ERROR)
    duration = sum(r.duration_ms for r in results)
    return RunSummary(
        project=config.project_name,
        mode=config.mode,
        base_url=config.base_url,
        total=len(results),
        passed=passed,
        failed=failed,
        skipped=skipped,
        errored=errored,
        duration_ms=duration,
        results=results,
        server_started=server_started,
        ready=True,
        ready_detail=ready_detail,
        startup_log_tail=startup_tail,
    )


def _empty_run(
    config: Config,
    summary_code: CodeSummary | None,
    server_started: bool,
    ready: bool,
    ready_detail: str,
    startup_tail: str,
) -> RunSummary:
    return RunSummary(
        project=config.project_name,
        mode=config.mode,
        base_url=config.base_url,
        total=0,
        passed=0,
        failed=0,
        skipped=0,
        errored=0,
        duration_ms=0,
        results=[],
        server_started=server_started,
        ready=ready,
        ready_detail=ready_detail,
        startup_log_tail=startup_tail,
    )


def _count_label(summary: CodeSummary) -> str:
    if summary.mode is Mode.BACKEND:
        return f"{len(summary.endpoints)} endpoints"
    return f"{len(summary.pages)} pages"


def _artifact_list(paths: Paths) -> list[str]:
    candidates = [
        paths.code_summary_json,
        paths.prd_json,
        paths.test_plan_json,
        paths.test_strategy_json,
        paths.coverage_json,
        paths.test_results_json,
        paths.raw_report_md,
        paths.reports_dir / "summary.json",
        paths.reports_dir / "summary.md",
        paths.reports_dir / "summary.html",
        paths.tcm_cases_json,
        paths.tcm_runs_json,
    ]
    return [str(p) for p in candidates if p.exists()]


__all__ = ["LifecycleResult", "generate_only", "run_lifecycle"]
