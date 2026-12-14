"""无仓库前端发现：通过实时 DOM 爬取（Playwright）。

当 QA 只有开发/预发 URL（没有源码）时，Divine 驱动真实浏览器来发现应用：
识别并执行登录，然后遍历可达路由，记录每个页面的交互元素（输入框、按钮、
链接、data-testid）以及登录字段选择器。产物喂给前端计划/导出器，使生成的 UI
测试使用*实际发现*的选择器，而不是从源码推导的选择器。
异步实现（Playwright）；:func:`analyze_crawl` 是编排器调用的同步入口。
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field

from divine_lifecycle.models import CodeSummary, Mode, Page

_EXTRACT_JS = """
() => {
  const sel = (el) => el.getAttribute('data-testid');
  const inputs = [...document.querySelectorAll('input,textarea,select')].map(e => ({
    testid: sel(e), type: e.getAttribute('type') || e.tagName.toLowerCase(),
    name: e.getAttribute('name') || '', placeholder: e.getAttribute('placeholder') || '',
    autocomplete: e.getAttribute('autocomplete') || ''
  }));
  const buttons = [...document.querySelectorAll('button,[role=button],input[type=submit]')].map(e => ({
    testid: sel(e), text: (e.innerText || e.value || '').trim().slice(0,40)
  }));
  const links = [...document.querySelectorAll('a[href]')].map(e => e.getAttribute('href'))
    .filter(h => h && h.startsWith('/'));
  const testids = [...document.querySelectorAll('[data-testid]')].map(sel);
  return { inputs, buttons, links: [...new Set(links)], testids: [...new Set(testids)] };
}
"""


@dataclass
class LoginSelectors:
    email: str = ""
    password: str = ""
    submit: str = ""
    error: str = ""


@dataclass
class CrawlResult:
    summary: CodeSummary
    login: LoginSelectors
    page_testids: dict[str, list[str]] = field(default_factory=dict)
    # 每条路由的交互元素摘要（{"inputs": [...], "buttons": [...]}）
    # —— 作为 LLM 代码生成的输入，使生成的 Playwright 即使在
    # 完全没有 data-testid 约定的应用上也能用真实选择器。
    page_elements: dict[str, dict[str, object]] = field(default_factory=dict)


def _pick_testid(items: list[dict[str, object]], *needles: str) -> str:
    """按 testid/name/type/autocomplete 中的子串匹配最佳 data-testid。"""
    for it in items:
        hay = _element_search_text(it)
        if it.get("testid") and _contains_all(hay, needles):
            return str(it["testid"])
    return ""


def _element_search_text(item: dict[str, object]) -> str:
    fields = ("testid", "name", "type", "autocomplete", "placeholder")
    return " ".join(str(item.get(field, "")) for field in fields).lower()


def _contains_all(haystack: str, needles: tuple[str, ...]) -> bool:
    return all(needle in haystack for needle in needles)


def _enqueue_links(queue: list[str], links: list[str], visited: set[str], limit: int) -> None:
    for link in links:
        if link not in visited and len(queue) < limit:
            queue.append(link)


async def _crawl(base_url: str, username: str, password: str, max_pages: int) -> CrawlResult:
    from playwright.async_api import async_playwright

    base = base_url.rstrip("/")
    pages: list[Page] = []
    page_testids: dict[str, list[str]] = {}
    page_elements: dict[str, dict[str, object]] = {}
    login = LoginSelectors()
    visited: set[str] = set()
    page_routes: set[str] = set()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context()
        page = await ctx.new_page()

        await page.goto(base + "/", wait_until="networkidle")
        anon_url = page.url
        data = await page.evaluate(_EXTRACT_JS)

        # 识别登录表单（邮箱 + 密码输入框）
        email_sel = _pick_testid(data["inputs"], "email") or _pick_testid(data["inputs"], "user")
        pwd_sel = _pick_testid(data["inputs"], "password")
        if email_sel and pwd_sel:
            login.email = email_sel
            login.password = pwd_sel
            login.submit = (
                _pick_testid(data["buttons"], "submit")
                or _pick_testid(data["buttons"], "login")
                or _pick_testid(data["buttons"], "sign")
            )
            login.error = _pick_testid(data["inputs"], "error") or ""
            route = _route_of(anon_url, base)
            pages.append(
                Page(
                    route=route or "/login", name="LoginPage", protected=False, source_file="crawl"
                )
            )
            page_routes.add(route or "/login")
            page_testids[route or "/login"] = data["testids"]
            page_elements[route or "/login"] = {
                "inputs": data["inputs"],
                "buttons": data["buttons"],
            }

            # 执行登录
            if username and password and login.submit:
                await page.get_by_test_id(login.email).fill(username)
                await page.get_by_test_id(login.password).fill(password)
                await page.get_by_test_id(login.submit).click()
                # SPA：路由在客户端切换 —— 等待 URL 离开
                # /login（任何新路由），而不是等待网络事件。
                with contextlib.suppress(Exception):
                    await page.wait_for_url(lambda u: "/login" not in u, timeout=8000)
                with contextlib.suppress(Exception):
                    await page.wait_for_load_state("networkidle", timeout=4000)

        # 收集可到达的内部路由（登录后）
        after = await page.evaluate(_EXTRACT_JS)
        home = _route_of(page.url, base)
        queue = list(dict.fromkeys([home, *after["links"]]))
        for href in queue:
            if len(visited) >= max_pages:
                break
            if not href or href in visited:
                continue
            visited.add(href)
            try:
                await page.goto(base + href, wait_until="networkidle", timeout=8000)
            except Exception:
                continue
            landed = _route_of(page.url, base)
            d = await page.evaluate(_EXTRACT_JS)
            protected = landed != href and ("login" in landed.lower())  # 被重定向到登录页
            name = _name_of(href)
            if href not in page_routes:
                pages.append(
                    Page(
                        route=href,
                        name=name,
                        protected=not protected and href != "/login",
                        source_file="crawl",
                    )
                )
                page_routes.add(href)
            page_testids[href] = d["testids"]
            page_elements[href] = {"inputs": d["inputs"], "buttons": d["buttons"]}
            _enqueue_links(queue, d["links"], visited, max_pages * 2)

        await browser.close()

    summary = CodeSummary(
        project_name="crawled-frontend",
        mode=Mode.FRONTEND,
        tech_stack=["Web", "crawled"],
        pages=pages,
        features=[p.name for p in pages],
        auth_flow="Login form discovered via DOM crawl." if login.email else "No login form found.",
    )
    return CrawlResult(
        summary=summary, login=login, page_testids=page_testids, page_elements=page_elements
    )


def _route_of(url: str, base: str) -> str:
    tail = url[len(base) :] if url.startswith(base) else url
    tail = tail.split("?", 1)[0].split("#", 1)[0]
    return tail or "/"


def _name_of(route: str) -> str:
    parts = [p for p in route.strip("/").split("/") if p and not p.startswith(":")]
    return ("".join(s.capitalize() for s in parts) or "Root") + "Page"


def analyze_crawl(base_url: str, username: str, password: str, max_pages: int = 12) -> CrawlResult:
    return asyncio.run(_crawl(base_url, username, password, max_pages))


__all__ = ["CrawlResult", "LoginSelectors", "analyze_crawl"]
