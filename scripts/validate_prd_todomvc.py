"""Exercise Divine's PRD endpoint against local official TodoMVC builds, with no real workspace.

Run from the project venv with a local Ollama server and the cached 3B model.
Only the optional --download flag requests upstream files, with exact origin and pinned hashes.
Generated actions are never evaluated as code. A narrow interpreter rejects unclear drafts.
A failed build, incomplete coverage or mismatched browser observation fails the run.
"""

# Full-width punctuation is part of the exact Chinese model inputs and parsing tests.
# ruff: noqa: RUF001
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import http.server
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

MODEL = "qwen2.5:3b-local"
BASE = "TodoMVC：新增待办事项。用户在应用顶部的输入框录入新待办。页面加载时，该输入框应自动获得焦点。按 Enter 键时，先去掉输入内容首尾的空白，检查结果是否为空。若为空，不创建待办；若不为空，则创建待办，将其追加到待办列表末尾，并清空输入框。"
# Requirement slices and witness inputs only; expected observations must come from the model.
FOCUSED = {
    "focus": "TodoMVC：页面加载时，顶部的新待办输入框应自动获得焦点。",
    "order": "TodoMVC：列表已有「旧记录」。在顶部输入框输入「新记录」，按 Enter 键创建待办，追加到列表末尾。必须在操作中注明已有值、新值和按键，预期写明全部条目的顺序。",
    "clear": "TodoMVC：在顶部输入框输入「核对账单」，按 Enter 键创建新待办，创建成功后应清空输入框。",
    "trim": "TodoMVC：在顶部输入框输入「  核对账单  」（首尾各两个空格），按 Enter 键后去掉首尾空格，将处理后的内容加入待办列表。操作中保留引号内空格，预期写明条目的最终文字。",
    "spaces": "TodoMVC：在顶部输入框中输入三个空格「   」，按 Enter 键时先去除首尾空白，结果为空时不创建待办。操作中必须指明三个空格和具体按键。",
}
RETRY_A = {
    "order": "TodoMVC 顺序。待办列表中已经有一行「晨会」。用户在输入框输入「复盘」并按 Enter 键。系统保留原行，把新行追加到原行之后。只生成一例，action 写明原有列表和输入及按键，expected 按从上到下的顺序写两个名称。",
    "trim": "TodoMVC 需求：用户输入「  跟单  」并按 Enter 键提交，新增待办文字必须去除首尾空格。用一步验证提交后的文字（不要验证输入过程中显示的值）。action 包含输入值及按键。",
    "spaces": "TodoMVC 需求：用户输入三个空格并按 Enter 键后，系统不得新增待办。只验证新增记录数量，不要求输入框状态。",
}
RETRY_B = {
    "order": "待办列表：已有「立项」，输入「交付」并按 Enter 键。需求是新项放在原有项目之后，不改变原来的顺序。请按第一行、第二行分别写出结果值。",
    "trim": "在顶部输入框输入「  报销  」并按 Enter 键，待办列表中新项是裁剪首尾空白后的文本。请给一条单步骤测试，用户动作包含 Enter，断言必须写出实际文本。",
    "spaces": "TodoMVC 中提交内容全为空格时，列表长度保持不变。测试操作：在输入框输入「   」（三个空格）并按 Enter 键。",
}


def say(*args):
    print(*args, flush=True)


def prepare(path):
    for k in list(os.environ):
        if k.startswith(
            ("DIVINE_", "OPENAI_", "ANTHROPIC_", "LANGCHAIN_", "LANGSMITH_", "OLLAMA_", "LITELLM_")
        ):
            os.environ.pop(k)
    os.chdir(path)
    os.environ.update(
        DIVINE_MODE="local",
        DIVINE_DATABASE_URL="sqlite+aiosqlite:///" + (path / "native.db").as_posix(),
        DIVINE_API_HOST="127.0.0.1",
        DIVINE_OTEL_DISABLED="true",
        DIVINE_ARTIFACTS_DIR=str(path / "artifacts"),
        DIVINE_AUTH_SECRET=secrets.token_urlsafe(44),
        DIVINE_SUPERADMIN_EMAIL="isolated-todo@example.com",
        DIVINE_SUPERADMIN_PASSWORD=secrets.token_urlsafe(24),
        DIVINE_SUPERADMIN_WORKSPACE_NAME="Isolated Todo QA",
        DIVINE_ENCRYPTION_KEY=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        NO_PROXY="localhost,127.0.0.1",
        LITELLM_LOCAL_MODEL_COST_MAP="True",
        LITELLM_TELEMETRY="False",
        LITELLM_MODE="PRODUCTION",
        TEMP=str(path),
        TMP=str(path),
    )


def request(client, method, route, code=200, **kwargs):
    response = client.request(method, route, **kwargs)
    if response.status_code != code:
        raise RuntimeError(f"{method} {route} -> {response.status_code} expected {code}")
    if code == 204:
        return
    if "text/event-stream" in response.headers.get("content-type", ""):
        return [
            (block.splitlines()[0][7:], json.loads(block.splitlines()[1][6:]))
            for block in response.text.replace("\r\n", "\n").split("\n\n")
            if block.strip()
        ]
    return response.json()


def login(client):
    client.cookies.clear()
    request(
        client,
        "POST",
        "/auth/cookie/login",
        204,
        data={
            "username": os.environ["DIVINE_SUPERADMIN_EMAIL"],
            "password": os.environ["DIVINE_SUPERADMIN_PASSWORD"],
        },
    )
    me = request(client, "GET", "/api/v1/auth/me")
    workspace = me["memberships"][0]["workspace"]["id"]
    client.headers["X-Workspace-Id"] = workspace
    return workspace


def generate(c, ws, pid, kind, prd):
    suite = request(c, "POST", "/api/v1/suites", 201, json={"name": kind, "projectId": pid})["id"]
    say("GENERATE", kind)
    events = request(
        c,
        "POST",
        "/api/v1/generators/prd",
        json={
            "target_suite_id": suite,
            "prd_text": prd,
            "seed": 42,
            "default_target_kind": "FE_WEB",
        },
    )
    if not events or events[-1][0] != "complete":
        say("Model generation failed", events[-1][1].get("code") if events else "no events")
        return []
    final = events[-1][1]
    ids = [event["public_id"] for name, event in events if name == "case"]
    assert (
        ids
        and len(ids) == len(set(ids))
        and ids == final["public_ids"]
        and final["cases_created"] == len(ids)
    )
    assert [name for name, data in events] == ["progress"] + ["case"] * len(ids) + ["complete"]
    assert login(c) == ws
    cases = request(c, "GET", "/api/v1/test-cases", params={"suiteId": suite, "limit": 80})["items"]
    details = [request(c, "GET", "/api/v1/test-cases/" + item["id"]) for item in cases]
    assert sorted(ids) == sorted(item["public_id"] for item in details)
    assert all(d["source"] == "AI" and d["status"] == "DRAFT" and d["steps"] for d in details)
    with contextlib.closing(sqlite3.connect("file:native.db?mode=ro", uri=True)) as db:
        row = db.execute(
            """SELECT a.provider,a.model_id,a.status,p.version,a.tokens_in,a.tokens_out
          FROM agent_sessions a JOIN prompt_versions p ON p.id=a.prompt_version_id WHERE a.id=?""",
            (final["agent_session_id"],),
        ).fetchone()
        assert (
            row[:3] == ("ollama", MODEL, "completed")
            and row[4] == final["tokens_in"] > 0
            and row[5] == final["tokens_out"] > 0
        )
        sql_steps = db.execute(
            'SELECT c.public_id,s."order",s.action,s.expected FROM test_cases c JOIN test_steps s ON c.id=s.case_id WHERE c.suite_id=?',
            (suite,),
        ).fetchall()
        assert sorted(sql_steps) == sorted(
            (d["public_id"], s["order"], s["action"], s["expected"])
            for d in details
            for s in d["steps"]
        )
    say("STORED", kind, len(ids), "cases", row)
    for item in sorted(sql_steps):
        say(repr(item))
    return details


def collect(path, port):
    import httpx
    from divine_api.main import create_app
    from fastapi.testclient import TestClient

    server = f"http://127.0.0.1:{port}"
    local = httpx.get(server + "/api/tags", trust_env=False).raise_for_status().json()["models"]
    digest = next(item["digest"] for item in local if item["name"] == MODEL)
    say("CACHED", MODEL, digest)
    found = {}
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        ws = login(client)
        pid = request(
            client,
            "POST",
            "/api/v1/projects",
            201,
            json={"name": "Native Todo", "slug": "native-todo"},
        )["id"]
        llm = f"/api/v1/workspaces/{ws}/llm-config"
        request(
            client,
            "PUT",
            llm,
            json={"provider": "ollama", "model": MODEL, "config": {"base_url": server}},
        )
        assert request(client, "POST", llm + "/test")["ok"]
        work = [("original", BASE), *FOCUSED.items(), *RETRY_A.items(), *RETRY_B.items()]
        for i, (name, prd) in enumerate(work):
            if name in found:
                continue
            details = generate(client, ws, pid, f"{i}-{name}", prd)
            for key, plan in interpret(details).items():
                if name == "original" or key == name:
                    found.setdefault(key, plan)
            say("COVERAGE", name, sorted(found))
        loaded = httpx.get(server + "/api/ps", trust_env=False).raise_for_status().json()["models"]
        assert any(r["digest"] == digest for r in loaded)
    return found


def parse_step(action, expected):
    """Narrow Chinese adapter. Reject missing triggers and ambiguous outcomes."""
    plans = {}

    def quoted(s):
        return [m.group(1) for m in re.finditer(r"""[「'"“‘]([^」'"”’]+)[」'"”’]""", s)]

    if (
        re.search("打开|加载|访问|进入", action)
        and not re.search(r"点击|单击|聚焦|选中", action)
        and "输入框" in expected
        and re.search("获得焦点|自动聚焦|获取焦点", expected)
    ):
        plans["focus"] = (None, None, True)
    trigger = re.search(r"Enter|回车", action, re.I)
    if not trigger:
        return plans
    before = action[: trigger.start()]
    vals = quoted(before)
    if (
        not vals
        and re.search("三个空格|3个空格", before)
        and not re.search(r"[（(] +[）)]", before)
    ):
        vals = ["   "]
    raw = re.search(r"(?:文本|输入)( {2,}\S(?:.*?\S)? {2,})(?=并按|按下|按)", before)
    if not vals and raw:
        vals = [raw.group(1)]
    if not vals:
        return plans
    new = vals[-1]
    if new and not new.strip():
        if re.search(
            "未创建|未新增|不创建|不新增|不添加|没有新增|无新增|数量不变|列表不变|列表长度保持不变|无变化|不会创建|不会新增|不产生|没有创建|没有添加",
            expected,
        ) and not re.search("输入框.*(清空|显示为空|变空)", expected):
            plans["spaces"] = (None, new, [])
        return plans
    if (
        re.search("输入框.{0,8}(?:清空|为空|变空|没有内容)|清空.{0,5}输入框", expected)
        and "不为空" not in expected
    ):
        plans["clear"] = (None, new, "")
    if new.startswith(" ") and new.endswith(" "):
        values = quoted(expected)
        plain = re.search(r"(?:文字|文本|内容)(?:为|是|等于)([^\s。，,]+)$", expected)
        if not values and plain:
            values.append(plain.group(1))
        if len(values) == 1 and values[0] == new.strip():
            plans["trim"] = (None, new, [values[0]])
    if (
        len(vals) == 2
        and not re.search("输入框中已有", before)
        and re.search("已有|已存在|已经有|有一|包含|初始|存在|原有|」后输入", before)
    ):
        old = vals[0]
        sequence = quoted(expected)
        if len(sequence) == 2 and set(sequence) == {old, new} and old != new:
            if re.search("位于.{1,30}之后|排在.{1,30}后面", expected):
                sequence = sequence[::-1]
            elif not re.search("顺序|依次|第一|第1", expected):
                return plans
            if sequence == [old, new]:
                plans["order"] = (old, new, sequence)
    return plans


def interpret(details):
    compiled = {}
    for case in sorted(details, key=lambda d: d["public_id"]):
        if len(case["steps"]) != 1:
            continue
        step = case["steps"][0]
        for name, p in parse_step(step["action"], step["expected"]).items():
            compiled.setdefault(name, (case["public_id"], *p))
    return compiled


KNOWN = {
    "react": {
        "index.html": "23b40a8b71f26e44f3e72e682188a3ab238d17fd375ff0ec06295af9971fa959",
        "app.bundle.js": "6197ad9358985fb3f745aef3fca9abbe2fc7f0cd35cd4525cb8570107ae6b78a",
        "base.js": "8cfbaa8d2bc03e2e52a8b7788e041efda231a17e2a25c8bc4bfe2659adc5bb90",
        "app.css": "a0ccea8c39f22bcad35a2821b1e1009a05e028e51884649d0cd1552776b0fdef",
    },
    "javascript-es6": {
        "index.html": "3f5e2a1f370e7326c9523fdbaf07a3d98ab11e5fb0dd243ff83d276559f1d87a",
        "app.bundle.js": "01b56caf970328499b1ea12a405bd4c03e27bc4bad6d6e36d49884fe75159fac",
        "base.js": "12d217a42e7349e522ee100e833b734471aa2d14823defa5e1bd77802cf67a9d",
        "app.css": "399c4f5ba333eabe3cd3fa4ea6c7093dc0a9440aa32ed90d71d7df485069c6c1",
    },
}
MUTATIONS = {
    "focus": ("app.bundle.js", b'autoFocus:!0,"aria-label":r', b'autoFocus:!1,"aria-label":r'),
    "order": (
        "app.bundle.js",
        b"case _t:return e.concat({id:$t(),title:t.payload.title,completed:!1})",
        b"case _t:return [{id:$t(),title:t.payload.title,completed:!1}].concat(e)",
    ),
    "clear": (
        "app.bundle.js",
        b'e(n),o||(t.target.value="")',
        b"e(n),o||(t.target.value=t.target.value)",
    ),
    "trim": (
        "app.bundle.js",
        b"const n=t.target.value.trim();(o||0!==n.length)",
        b"const n=t.target.value;(o||0!==n.trim().length)",
    ),
    "spaces": (
        "app.bundle.js",
        b"(o||0!==n.length)&&(e(n)",
        b"(o||0!==t.target.value.length)&&(e(n)",
    ),
}


class Handler(http.server.BaseHTTPRequestHandler):
    files: dict[str, bytes]
    errors: dict[str, tuple[str, bytes, bytes]]

    def do_GET(self):
        path = self.path.split("?", 1)[0].split("/")
        if len(path) != 3 or path[1] not in [*self.errors, "real"] or path[2] not in self.files:
            self.send_response(404)
            self.end_headers()
            return
        _, mode, file = path
        data = self.files[file]
        if mode != "real" and file == self.errors[mode][0]:
            _, a, b = self.errors[mode]
            data = data.replace(a, b)
        self.send_response(200)
        self.send_header(
            "Content-Type",
            {"html": "text/html", "js": "application/javascript", "css": "text/css"}[
                file.split(".")[-1]
            ]
            + "; charset=utf-8",
        )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@contextlib.contextmanager
def browser(engine, files, chrome):
    from playwright.sync_api import sync_playwright

    Handler.files = files
    Handler.errors = MUTATIONS if engine == "react" else {}
    for f, a, _b in Handler.errors.values():
        assert files[f].count(a) == 1, (f, a)
    with (
        http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server,
        sync_playwright() as pw,
    ):
        host = f"http://127.0.0.1:{server.server_port}"
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        br = pw.chromium.launch(
            executable_path=chrome,
            channel=None if chrome else "chrome",
            headless=True,
            chromium_sandbox=True,
            args=["--disable-background-networking"],
        )
        say("Real Chrome", br.version, host)
        try:
            ctx = br.new_context(service_workers="block")
            offsite = []

            def routing(route):
                if route.request.url.startswith(host + "/"):
                    return route.continue_()
                offsite.append(route.request.url)
                route.abort()

            ctx.route("**/*", routing)
            page = ctx.new_page()
            js_errors = []
            page.on("pageerror", lambda exc: js_errors.append(str(exc)))
            page.set_default_timeout(2800)
            yield Page(page, host, KNOWN[engine]["index.html"])
            say("Unhandled JS errors", js_errors, "off-site requests blocked", len(offsite))
            assert not js_errors, js_errors
            ctx.close()
        finally:
            br.close()
            server.shutdown()
            th.join(timeout=3)


class Page:
    def __init__(self, page, host, digest):
        self.digest = digest
        self.p = page
        self.host = host
        self.inp = page.locator(".new-todo")
        self.labels = page.locator(".todo-list li label")

    def open(self, mode="real"):
        resp = self.p.goto(f"{self.host}/{mode}/index.html", wait_until="load")
        assert resp.ok
        self.inp.wait_for(state="visible")
        if mode == "real":
            assert hashlib.sha256(resp.body()).hexdigest() == self.digest
        assert self.texts() == []

    def texts(self):
        return self.labels.all_text_contents()

    def send(self, value):
        self.inp.fill(value)
        assert self.inp.input_value() == value
        self.inp.press("Enter")

    def focused(self):
        from playwright.sync_api import TimeoutError as PWTimeout

        try:
            self.p.locator(".new-todo:focus").wait_for(state="attached", timeout=850)
        except PWTimeout:
            return False
        return True


def replay_one(page, key, plan, variant="real"):
    pid, existing, entry, expected = plan
    page.open(variant)
    if key == "focus":
        actual = page.focused()
    else:
        if existing is not None:
            page.send(existing)
            assert page.texts() == [existing]
        page.send(entry)
        if key == "clear":
            assert page.texts() == [entry.strip()]
            actual = page.inp.input_value()
        else:
            actual = page.texts()
    say(
        "MODEL",
        pid,
        variant,
        key,
        repr(entry),
        "expected",
        repr(expected),
        "got",
        repr(actual),
        actual == expected,
    )
    return actual == expected


def read_assets(engine, path):
    import httpx

    files = {}
    for name, sha in KNOWN[engine].items():
        if path:
            data = (path / engine / name).read_bytes()
        else:
            tail = "" if name == "index.html" else name
            response = httpx.get(
                f"https://todomvc.com/examples/{engine}/dist/{tail}",
                timeout=20,
                follow_redirects=False,
            )
            data = response.raise_for_status().content
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError(f"Unverified asset: {engine}/{name}")
        files[name] = data
    return files


def check(plans, targets, chrome):
    missing = sorted(set(FOCUSED) - plans.keys())
    say("MISSING REQUIREMENTS", missing)
    ok = not missing
    for engine, files in targets.items():
        say("TARGET", engine)
        with browser(engine, files, chrome) as page:
            passed = {name: replay_one(page, name, plan) for name, plan in plans.items()}
            say(engine, sum(passed.values()), "/ 5", passed)
            ok &= all(passed.values())
            if engine == "react":
                detected = {
                    name: not replay_one(page, name, plan, name) for name, plan in plans.items()
                }
                say("Negative controls detected", sum(detected.values()), "/ 5", detected)
                ok &= all(detected.values())
    return 0 if ok else 1


def main():
    if not __debug__:
        raise RuntimeError("Run without Python -O: this test relies on assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model-port", type=int, default=11434, help="Loopback port of a running Ollama server"
    )
    parser.add_argument(
        "--chrome", help="Optional Chrome binary; otherwise Playwright channel chrome"
    )
    parser.add_argument(
        "--target",
        choices=["both", *KNOWN],
        default="both",
        help="Both includes a known reverse-order failure in the official ES6 sample",
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--assets",
        type=Path,
        help="Parent of react/ and javascript-es6/ containing pinned official files",
    )
    source.add_argument(
        "--download",
        action="store_true",
        help="Read pinned static files from todomvc.com into memory (no repository fetch)",
    )
    parser.add_argument("--workspace", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    script = Path(__file__).resolve()
    if args.workspace is None:
        # Parent cleans up only its own temporary DB after Windows releases file handles.
        with tempfile.TemporaryDirectory(dir=script.parent.parent, prefix=".qa-todo-") as work:
            return subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-X",
                    "utf8",
                    str(script),
                    *sys.argv[1:],
                    "--workspace",
                    work,
                ],
                check=False,
            ).returncode
    workspace = args.workspace.resolve(strict=True)
    if (
        workspace.parent != script.parent.parent
        or not workspace.name.startswith(".qa-todo-")
        or any(workspace.iterdir())
    ):
        raise ValueError("Expected a new isolated project-local workspace")
    assets = args.assets.resolve(strict=True) if args.assets else None
    prepare(workspace)
    targets = {
        engine: read_assets(engine, assets) for engine in KNOWN if args.target in ("both", engine)
    }
    plans = collect(workspace, args.model_port)
    return check(plans, targets, args.chrome)


if __name__ == "__main__":
    raise SystemExit(main())
