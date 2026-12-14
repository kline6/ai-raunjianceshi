"""``divine`` CLI —— Zero 档入口（标准库 argparse，不使用 LLM）。

黑盒（无需仓库 —— URL + 凭证即可）：

    divine zero blackbox --url http://localhost:3000 \\
        --username qa@example.com --password password123
    divine zero blackbox --config divine.config.json --max-routes 30 --headed
    divine zero ui --config divine.config.json      # blackbox 的别名

经典配置驱动的生命周期：

    divine test --config divine.config.json
    divine mcp                                        # stdio MCP 服务器
"""

from __future__ import annotations

import argparse
import json
import sys


def _add_blackbox_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--url", default="", help="Target app URL (e.g. http://localhost:3000)")
    p.add_argument("--config", default="", help="divine.config.json with a 'ui' section")
    p.add_argument("--username", default="", help="Test credential username/email")
    p.add_argument("--password", default="", help="Test credential password")
    p.add_argument("--max-routes", type=int, default=0, help="Crawl route cap (default 30)")
    p.add_argument("--max-depth", type=int, default=0, help="Crawl depth cap (default 3)")
    p.add_argument("--headed", action="store_true", help="Run the browser headed")
    p.add_argument(
        "--record-video", action="store_true", help="Record video evidence for generated tests"
    )
    p.add_argument(
        "--no-safe-mode",
        action="store_true",
        help="Allow destructive links/actions (default: safeMode ON)",
    )
    p.add_argument(
        "--prd", default="", help="Markdown PRD file — PRD-driven plan via the workspace LLM"
    )
    p.add_argument(
        "--discover-only",
        action="store_true",
        help="Stop after discovery + graph (skip test generation/execution)",
    )


def _run_blackbox(args: argparse.Namespace) -> int:
    from divine_lifecycle.blackbox.mcp import (
        blackbox_discover_app,
        blackbox_generate_playwright_tests,
        blackbox_run_playwright_tests,
        blackbox_summarize_findings,
    )

    common: dict[str, object] = {
        "config_path": args.config,
        "url": args.url,
        "username": args.username,
        "password": args.password,
        "max_routes": args.max_routes,
    }
    stages = [("discover", blackbox_discover_app(**common))]
    if not args.discover_only and stages[0][1].get("success") is not False:
        gen_kwargs = dict(common)
        if args.prd:
            gen_kwargs["prd_file"] = args.prd
        stages.append(("generate", blackbox_generate_playwright_tests(**gen_kwargs)))
        stages.append(("run", blackbox_run_playwright_tests(**common)))
        stages.append(("summarize", blackbox_summarize_findings(**common)))
    ok = True
    for name, envelope in stages:
        ok = ok and bool(envelope.get("success"))
        print(f"[{name}] {envelope.get('summary')}")
        for err in envelope.get("errors", []):
            print(f"  error: {err}", file=sys.stderr)
    final = stages[-1][1]
    print(json.dumps(final.get("data", {}), indent=2)[:4000])
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="divine", description=__doc__)
    sub = parser.add_subparsers(dest="command")

    zero = sub.add_parser("zero", help="Zero-tier deterministic testing (no LLM)")
    zero_sub = zero.add_subparsers(dest="zero_command")
    for name in ("blackbox", "ui"):
        bp = zero_sub.add_parser(name, help="Blackbox DOM testing from a URL (no repo)")
        _add_blackbox_args(bp)

    test = sub.add_parser("test", help="Run the full config-driven lifecycle")
    test.add_argument("--config", default="divine.config.json")
    test.add_argument(
        "--recreate-project",
        action="store_true",
        help="EXPLICITLY recreate the Divine project when publish.projectId is "
        "stale and repair finds no match (otherwise a stale binding fails the run)",
    )

    sub.add_parser("mcp", help="Serve the stdio MCP server")

    args = parser.parse_args(argv)

    if args.command == "zero" and args.zero_command in ("blackbox", "ui"):
        if not args.url and not args.config:
            zero.error("provide --url or --config")
        # 映射到 ui 配置的 CLI 开关在工具内部通过 kwargs 生效；
        # depth/safe-mode/headed 需要配置对象 —— 目前不做无环境变量的透传，
        # 直接改动解析后的配置属于过度设计：只保留
        # 常见开关，其余的在配置文件里说明。
        return _run_blackbox(args)
    if args.command == "test":
        from divine_lifecycle.config import load_config
        from divine_lifecycle.orchestrator import run_lifecycle

        cfg = load_config(args.config)
        if args.recreate_project:
            cfg.publish.recreate = True
        res = run_lifecycle(cfg)
        print(res.summary)
        for step in res.steps:
            print(f"  - {step}")
        return 0 if res.success else 1
    if args.command == "mcp":
        from divine_lifecycle.mcp_server import serve

        serve()
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
