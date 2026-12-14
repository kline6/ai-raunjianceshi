"""LLM 桥 —— 生命周期侧面向 Divine LLM 代理的客户端。

生命周期本身从不持有 LLM 提供方密钥。它调用 Divine 服务器上的
``POST /api/v1/llm/complete``（用发布时同一个 ``DIVINE_API_KEY`` 认证）；
服务器按工作区中处于活动状态、经 AES 加密的 LLM 配置执行补全。若会话中途
就绪状态丢失，服务器返回 409，后续增强随即停止。
两项能力：

* :meth:`RemoteLlmClient.propose_edge_cases` —— 真正的计划增强
  （实现 :class:`divine_lifecycle.enrich.LlmClient` 协议）。
* :meth:`RemoteLlmClient.generate_frontend_body` —— 按计划的
  Playwright 代码生成：给定一个计划用例 + 爬取到的 DOM 摘要，模型为不遵循任何
  testid 约定的应用编写 ``async def _body(page)``。
SDK 的导入保持惰性，使生命周期核心仍然只依赖标准库。
"""

from __future__ import annotations

import json
import os
import re
from typing import TYPE_CHECKING

from divine_lifecycle.enrich import EdgeSuggestion
from divine_lifecycle.models import Priority

if TYPE_CHECKING:
    from divine_lifecycle.analyzers.crawl import CrawlResult
    from divine_lifecycle.blackbox.models import ElementInfo
    from divine_lifecycle.config import Config
    from divine_lifecycle.models import CodeSummary, PlanCase

_PRIORITY = {"high": Priority.HIGH, "medium": Priority.MEDIUM, "low": Priority.LOW}


def _edge_steps(value: object) -> list[tuple[str, str]]:
    if not isinstance(value, list):
        return []
    steps: list[tuple[str, str]] = []
    for step in value:
        if isinstance(step, (list, tuple)) and len(step) == 2:
            kind = "assertion" if str(step[0]).lower() == "assertion" else "action"
            steps.append((kind, str(step[1])))
    return steps


def _discovery_element_lines(elements: list[ElementInfo]) -> list[str]:
    from divine_lifecycle.blackbox.selector import build_locator, describe

    return [
        f"  {element.kind or element.tag} '{describe(element)}': {build_locator(element)}"
        for element in elements[:14]
    ]


# 生成的测试体运行在固定的导出器外壳里 —— 这些名字
# 都在作用域内。模型必须使用它们，且不需要导入任何其他东西。
_CODEGEN_SYSTEM = """You are a senior QA automation engineer writing one Playwright (Python, async) test body.

Output ONLY Python code (no markdown fences, no prose) of exactly this shape:

async def _body(page):
    _begin("action", "<step description>")
    ...playwright actions...
    await _ok(page)
    _begin("assertion", "<what is verified>")
    ...expect(...) assertions...
    await _ok(page)

Contract (already in scope — do NOT import anything):
- page: playwright.async_api Page; expect: playwright's expect; TIMEOUT (ms)
- BASE_URL, USERNAME, PASSWORD: strings from config
- _begin(step_type, description): starts a recorded step ("action"/"assertion")
- await _ok(page): closes the current step (screenshot). EVERY step needs it.
- Do NOT call _login() unless the provided login selectors are data-testids.

Selector policy, in priority order:
1. data-testid from the provided page digest → page.get_by_test_id("...")
2. otherwise the digest's input name/placeholder/type → page.locator('input[name="..."]') / get_by_placeholder
3. otherwise button text → page.get_by_role("button", name="...")
Never invent selectors that are not derivable from the digest.
Keep it to 3-7 steps.
Assertion policy — assert ONLY what the planned steps demand, using observable outcomes:
- element visibility (expect(...).to_be_visible(timeout=TIMEOUT)), URL ("..." in page.url), row counts, visible text.
- NEVER assert focus, CSS, animation, or any behavior the digest/steps do not explicitly state.
- NEVER assert literal values you did not see in the digest — no guessed URLs, route names,
  user names, or emails. For navigation outcomes assert the URL CHANGED from the previous
  route (capture `before = page.url` first), or that a digest element became visible.
- For negative cases (invalid/empty input) assert: an error element is visible OR the URL did not change — nothing more.

API cheat-sheet — use ONLY these patterns (anything else risks a runtime error):
    await locator.fill("...") / await locator.click()
    await expect(locator).to_be_visible(timeout=TIMEOUT)
    await expect(locator).to_contain_text("...")
    n = await locator.count()
    before = page.url
    ...action...
    await page.wait_for_timeout(800)
    assert page.url != before          # navigation happened
    assert page.url == before          # stayed put
Forbidden (will crash): the `re` module (NOT in scope), expect(...).to_have_url(...),
page.wait_for_url(...) inside the body, calling a Locator like a function.
Placeholders/labels are ATTRIBUTES, not text — never assert them via to_contain_text;
assert the element is visible instead. Text assertions may use ONLY strings that appear
in a route's "visible text" sample, copied EXACTLY (matching is case-sensitive).
ALWAYS append .first to any get_by_text/get_by_role lookup you write yourself —
strict mode fails on multiple matches.
"""


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n", "", t)
        t = re.sub(r"\n```\s*$", "", t)
    return t.strip()


def _extract_json_array(text: str) -> list[object]:
    """尽力而为：在补全内容里找到第一个 JSON 数组。"""
    t = _strip_fences(text)
    start, end = t.find("["), t.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        parsed = json.loads(t[start : end + 1])
    except ValueError:
        return []
    return parsed if isinstance(parsed, list) else []


class LlmClientBase:
    """构建在单一 ``_complete()`` 接缝上的 LLM 能力。

    每项能力（边界用例建议、PRD 规划、前端代码生成）都与后端无关 —— 只调用
    ``self._complete``。具体后端 :class:`RemoteLlmClient` 提供该方法。既有约定
    （``_complete`` 失败时返回 ``""``）正是回退链条的驱动力。
    """

    def _complete(self, prompt: str, *, system: str | None = None, max_tokens: int = 4096) -> str:
        raise NotImplementedError

    # -- 增强（LlmClient 协议） --------------------------------------
    def propose_edge_cases(
        self, summary: CodeSummary, existing_titles: set[str]
    ) -> list[EdgeSuggestion]:
        endpoints = [f"{e.method} {e.path}" for e in summary.endpoints][:40]
        pages = [f"{p.route} ({'protected' if p.protected else 'public'})" for p in summary.pages][
            :40
        ]
        prompt = (
            "Propose up to 5 NEW high-value edge-case tests for this app.\n"
            f"Mode: {summary.mode.value}\n"
            f"Endpoints: {json.dumps(endpoints)}\n"
            f"Pages: {json.dumps(pages)}\n"
            f"Existing test titles (do NOT duplicate): {json.dumps(sorted(existing_titles))}\n\n"
            "Reply with ONLY a JSON array; each item:\n"
            '{"title": "snake_case_sentence", "description": "...", "category": "...",'
            ' "priority": "High|Medium|Low", "source_ref": "<METHOD /path or fe:llm /route>",'
            ' "steps": [["action", "..."], ["assertion", "..."]]}'
        )
        out: list[EdgeSuggestion] = []
        for item in _extract_json_array(self._complete(prompt, max_tokens=2048)):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip().lower().replace(" ", "_")
            if not title or title in existing_titles:
                continue
            steps = _edge_steps(item.get("steps"))
            if not steps:
                continue
            out.append(
                EdgeSuggestion(
                    archetype="llm",
                    title=title[:200],
                    description=str(item.get("description", ""))[:500],
                    category=str(item.get("category", "LLM"))[:60] or "LLM",
                    priority=_PRIORITY.get(str(item.get("priority", "")).lower(), Priority.MEDIUM),
                    source_ref=str(item.get("source_ref", "")) or "fe:llm /",
                    steps=steps,
                )
            )
            if len(out) >= 5:
                break
        return out

    # -- PRD 驱动的规划（PRD 上传流程） ------------------------------------
    def plan_from_prd(
        self,
        prd_context: str,
        app_context: str,
        existing_titles: set[str],
        *,
        max_cases: int = 15,
        allow_mutation: bool = False,
    ) -> list[dict[str, object]]:
        """把上传的 PRD（markdown）与应用的发现结果转成语义测试计划。
        返回原始 case dict；调用方据此构造 PlanCases 并生成代码。
        空列表 = LLM 不可用/无法使用 → 调用方保留确定性基线。
        """
        mutation_rule = (
            "Mutating flows (create/update) ARE allowed when the PRD demands them."
            if allow_mutation
            else (
                "SAFE MODE: never propose destructive/mutating flows "
                "(no delete/publish/payment; creates only when clearly reversible)."
            )
        )
        prompt = (
            "You are planning UI tests for a web app from its product spec.\n\n"
            f"=== PRODUCT SPEC (uploaded PRD) ===\n{prd_context}\n\n"
            f"=== DISCOVERED APP REALITY (live DOM crawl) ===\n{app_context}\n\n"
            f"Existing test titles (do NOT duplicate): {json.dumps(sorted(existing_titles))}\n\n"
            f"Propose up to {max_cases} tests that VERIFY THE PRD'S REQUIREMENTS "
            "against the discovered routes/elements. Cover positive AND negative "
            "paths per requirement. Only reference routes that exist in the "
            "discovery. The app may be freshly installed (empty data) — prefer "
            "flows that hold in an empty state (empty-state visible, validation, "
            f"auth) or that create their own data first. {mutation_rule}\n\n"
            "Reply with ONLY a JSON array; each item:\n"
            '{"title": "snake_case_sentence", "description": "which PRD requirement '
            'this verifies", "category": "...", "priority": "High|Medium|Low", '
            '"route": "/discovered/route", '
            '"steps": [["action", "..."], ["assertion", "..."]]}'
        )
        out: list[dict[str, object]] = []
        for item in _extract_json_array(self._complete(prompt, max_tokens=6000)):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip().lower().replace(" ", "_")
            steps = item.get("steps")
            if not title or title in existing_titles or not isinstance(steps, list):
                continue
            existing_titles.add(title)
            out.append(item)
            if len(out) >= max_cases:
                break
        return out

    # -- 前端代码生成 ------------------------------------------------------
    def generate_frontend_body(self, case: PlanCase, dom_context: str) -> str | None:
        """返回通过校验的 ``async def _body(page)`` 源码；失败返回 None。"""
        prompt = (
            f"Test case: {case.title}\n"
            f"Intent: {case.description}\n"
            "Planned steps:\n"
            + "\n".join(f"- [{s.type}] {s.description}" for s in case.steps)
            + f"\n\nApp context (crawled live DOM):\n{dom_context}\n"
        )
        code = _strip_fences(self._complete(prompt, system=_CODEGEN_SYSTEM, max_tokens=3000))
        return code if _valid_body(code) else None


class RemoteLlmClient(LlmClientBase):
    """经 Divine 服务器 ``/llm/complete`` 代理的 LLM。"""

    def __init__(self, api_url: str, token: str, workspace_id: str | None = None) -> None:
        self._api_url = api_url
        self._token = token
        self._workspace_id = workspace_id
        self._disabled = False  # 遇到 409 就绪错误时翻转

    def _complete(self, prompt: str, *, system: str | None = None, max_tokens: int = 4096) -> str:
        if self._disabled:
            return ""
        from divine_lifecycle.http_client import DivineAPIError, DivineClient

        try:
            with DivineClient(
                self._api_url,
                token=self._token,
                workspace_id=self._workspace_id or None,
                # 在慢网关下，计划/代码生成的补全耗时长 —— SDK
                # 默认的 30 秒经常在生成中途超时。
                timeout=180.0,
            ) as client:
                return client.llm_complete(prompt, system=system, max_tokens=max_tokens)
        except DivineAPIError as exc:  # 409 = 就绪状态丢失 → 不再继续请求
            if getattr(exc, "status_code", None) == 409:
                self._disabled = True
            return ""
        except Exception:  # 网络抖动 —— 绝不因为增强而让运行失败
            return ""


# 能编译但运行时崩溃 —— 直接拒绝并回退。
_RUNTIME_LANDMINES = (
    re.compile(r"\bre\."),  # 生成文件的作用域里没有 `re`
    re.compile(r"\.to_have_url\("),  # 模型会在这里传定位器/非法值
    re.compile(r"page\.wait_for_url\("),  # 测试体必须使用前后 URL 对比的模式
)


def _valid_body(code: str) -> bool:
    """对 LLM 输出的结构闸门 —— 形状不对就回退到确定性结果。"""
    if not code.startswith("async def _body(page):"):
        return False
    if "_ok(page)" not in code or "_begin(" not in code:
        return False
    if re.search(r"^\s*(import|from)\s", code, re.M):  # 外壳已提供一切
        return False
    if any(rx.search(code) for rx in _RUNTIME_LANDMINES):
        return False
    try:
        compile(code, "<llm-body>", "exec")
    except SyntaxError:
        return False
    return True


def build_dom_context(crawl: CrawlResult | None, summary: CodeSummary) -> str:
    """代码生成提示词可依赖的、按路由的紧凑摘要。"""
    lines: list[str] = []
    if crawl is not None and crawl.login.email:
        lines.append(
            "Login selectors (data-testid): "
            f"email={crawl.login.email} password={crawl.login.password} "
            f"submit={crawl.login.submit} error={crawl.login.error or '-'}"
        )
    for p in summary.pages[:12]:
        lines.append(f"Route {p.route} ({'protected' if p.protected else 'public'}):")
        if crawl is not None:
            tids = crawl.page_testids.get(p.route, [])
            if tids:
                lines.append(f"  testids: {json.dumps(tids[:30])}")
            els = crawl.page_elements.get(p.route, {})
            inputs = els.get("inputs")
            if isinstance(inputs, list) and inputs:
                lines.append(f"  inputs: {json.dumps(inputs[:15])}")
            buttons = els.get("buttons")
            if isinstance(buttons, list) and buttons:
                lines.append(f"  buttons: {json.dumps(buttons[:15])}")
    return "\n".join(lines) or "No DOM digest available — rely on the planned steps only."


def build_dom_context_from_discovery(discovery: object) -> str:
    """黑盒 ``DiscoveryResult`` 的紧凑摘要，供代码生成提示词使用。"""
    from divine_lifecycle.blackbox.models import DiscoveryResult

    if not isinstance(discovery, DiscoveryResult):
        return "No DOM digest available — rely on the planned steps only."
    lines: list[str] = []
    if discovery.login is not None and discovery.login.found():
        lines.append(
            "Login locators (Playwright expressions, ready to use): "
            f"username={discovery.login.username} password={discovery.login.password} "
            f"submit={discovery.login.submit}"
        )
        lines.append(
            "A helper `await _bb_login(page)` performing this login IS in scope — "
            "use it instead of re-implementing login."
        )
    for p in discovery.pages[:12]:
        lines.append(f"Route {p.route} (pattern={p.pattern}):")
        if p.row_locator:
            lines.append(f"  rows: {p.row_locator}")
        if p.search_locator:
            lines.append(f"  search: {p.search_locator}")
        lines.extend(_discovery_element_lines(p.inputs + p.buttons))
        if p.visible_text_sample:
            sample = " ".join(p.visible_text_sample.split())[:280]
            lines.append(f"  visible text (assert ONLY strings occurring here): {sample}")
    return "\n".join(lines)[:14_000]


def resolve_remote(config: Config) -> RemoteLlmClient | None:
    """按发布配置/环境变量构造代理客户端；不可达时返回 None。

    与 :mod:`divine_lifecycle.publish` 的密钥解析保持一致：配置优先，
    环境变量（``DIVINE_API_URL`` / ``DIVINE_API_KEY``）补齐空缺。
    """
    api_url = config.publish.api_url or os.environ.get("DIVINE_API_URL", "")
    token = config.publish.token or os.environ.get("DIVINE_API_KEY", "")
    if not api_url or not token:
        return None
    return RemoteLlmClient(api_url, token, config.publish.workspace_id or None)


def resolve_llm(config: Config) -> LlmClientBase | None:
    """解析由 Divine 服务器配置的工作区 LLM 代理。"""
    return resolve_remote(config)


def describe_llm_source(client: object) -> dict[str, object]:
    """本次生成的推理来自哪里（供信封与分析使用）。"""
    if client is None:
        return {"llm_source": "deterministic", "model": None}
    return {"llm_source": "workspace", "model": None}


__all__ = [
    "LlmClientBase",
    "RemoteLlmClient",
    "build_dom_context",
    "build_dom_context_from_discovery",
    "describe_llm_source",
    "resolve_llm",
    "resolve_remote",
]
