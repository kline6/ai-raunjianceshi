"""启发式 URL 爬虫生成器（M2 Task 3）。

纯启发式，不用 LLM —— 在每个层级都运行。给定起始 URL，爬虫
驱动内置的 ``playwright-mcp`` 服务商对站点做 BFS（受
``max_depth`` / ``max_pages`` 约束），对每个访问过的页面产出：

* 一份 **smoke** :class:`~divine_shared.schemas.generator_input.TestCaseDraft`
  —— 导航 —— 断言无控制台错误，以及
* （当 ``options.include_form_cases`` 为真时）每发现一个 ``<form>`` 产出一份
  **form** 草稿 —— 导航 —— 按字段类型选一个 Faker 值填入每个字段
  —— 提交 —— 等待导航/成功。

前沿扩展用 DOM 枚举 eval 发现的同源 ``<a href>`` 链接；
``same_origin_only`` 为真时丢弃非同源链接。

playwright-mcp 工具面
---------------------
我们只驱动内置服务商确实通告的工具（见
:mod:`divine_mcp.bundled.playwright` 的 ``DECLARED_TOOLS``）：

* ``browser.navigate`` —— 加载一个页面。
* ``browser.evaluate`` —— 在页面上下文执行 JS。既用于枚举
  表单+链接（``_DOM_ENUM_JS``），也用于读取收集在
  ``window.__divine_console_errors__`` 上的控制台错误（``_CONSOLE_ERRORS_JS``）。

服务商**没有**专门的 ``get_console_log`` 工具，因此爬虫
通过 ``evaluate`` 一个挂在 window 上的错误缓冲区来读取控制台错误；若
页面从未安装该缓冲区，eval 得到空列表，smoke 用例
就只断言「无控制台错误」。生成的*步骤*代码仍路由
经 ``playwright-mcp``，使执行器重新驱动同一套工具面。

``Faker`` 用确定性种子，使相同的站点图产出
逐字节相同的填充值 —— 生成的用例出现 diff 说明站点变了，而不是
RNG 变了。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from faker import Faker
from divine_shared.domain.enums import CaseSource, Priority, TargetKind
from divine_shared.schemas.generator_input import (
    CrawlerAuthConfig,
    CrawlerOptions,
    TestCaseDraft,
    TestStepDraft,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from divine_mcp.invoker import InvokeContext, McpInvoker

#: 每个爬虫步骤路由到的服务商（playwright-mcp，FE_WEB）。
_PROVIDER = "playwright-mcp"

#: 确定性 Faker 种子 —— 跨运行可复现的填充值。
_FAKER_SEED = 4242

#: 用于枚举页面上表单（及其字段）与锚点 href 的 JS。
_DOM_ENUM_JS = """(() => ({
  forms: [...document.querySelectorAll('form')].map(f => ({
    id: f.id || null,
    action: f.action || null,
    method: f.method,
    fields: [...f.querySelectorAll('input, textarea, select')].map(el => ({
      name: el.name, type: el.type || el.tagName.toLowerCase(),
      selector: el.id ? '#' + el.id : `[name="${el.name}"]`,
      required: el.required, placeholder: el.placeholder,
    })),
    submit_selector: f.querySelector('[type=submit]')?.id
      ? '#' + f.querySelector('[type=submit]').id
      : 'form button[type=submit]'
  })),
  links: [...document.querySelectorAll('a[href]')].map(a => a.href),
}))()"""

#: 用于读取收集在 window 缓冲区上的控制台错误的 JS（尽力而为）。
_CONSOLE_ERRORS_JS = "(() => (window.__divine_console_errors__ || []))()"


class UrlCrawler:
    """有状态的按请求爬虫。仅在单次 ``crawl`` 内复用。"""

    def __init__(
        self,
        mcp_invoker: McpInvoker,
        options: CrawlerOptions,
        auth: CrawlerAuthConfig,
    ) -> None:
        self._mcp = mcp_invoker
        self._options = options
        self._auth = auth
        self._faker = Faker(options.faker_locale)
        self._faker.seed_instance(_FAKER_SEED)

    # ------------------------------------------------------------------

    async def crawl(self, start_url: str, workspace_id: str) -> AsyncIterator[TestCaseDraft]:
        """从 ``start_url`` 做 BFS，每页产出一份 smoke 草稿（外加 form 草稿）。

        遵循 ``max_depth``（超出深度的链接永不入队）、``max_pages``
        （访问上限）与 ``same_origin_only``（丢弃非同源链接）。
        """
        # 惰性导入让 agent 包保持轻量，并避免硬依赖
        # 循环（mcp 导入 shared；agent 只在调用时刻导入两者）。
        from divine_mcp.invoker import InvokeContext

        origin = urlparse(start_url).hostname
        ctx = InvokeContext(
            workspace_id=workspace_id,
            target_kind=TargetKind.FE_WEB,
            actor_user_id=None,
        )

        queue: list[tuple[str, int]] = [(start_url, 0)]
        visited: set[str] = set()

        while queue and len(visited) < self._options.max_pages:
            url, depth = queue.pop(0)
            if url in visited or depth > self._options.max_depth:
                continue
            visited.add(url)

            await self._mcp.invoke(
                explicit_provider=_PROVIDER,
                tool="browser.navigate",
                arguments={"url": url, "wait_until": "networkidle"},
                ctx=ctx,
            )
            console_errors = await self._read_console_errors(ctx)
            yield self._smoke_case(url, console_errors)

            dom = await self._enumerate_dom(ctx)
            forms = _as_list(dom.get("forms"))
            links = _as_list(dom.get("links"))

            if self._options.include_form_cases:
                for index, form in enumerate(forms):
                    if isinstance(form, dict):
                        yield self._form_case(url, form, index)

            if depth + 1 <= self._options.max_depth:
                for link in links:
                    if not isinstance(link, str):
                        continue
                    if self._options.same_origin_only and urlparse(link).hostname != origin:
                        continue
                    if link not in visited:
                        queue.append((link, depth + 1))

    # ------------------------------------------------------------------

    async def _read_console_errors(self, ctx: InvokeContext) -> list[object]:
        """通过 ``browser.evaluate`` 尽力读取控制台错误（未命中则返回空）。"""
        result = await self._mcp.invoke(
            explicit_provider=_PROVIDER,
            tool="browser.evaluate",
            arguments={"expression": _CONSOLE_ERRORS_JS},
            ctx=ctx,
        )
        return _as_list(_eval_payload(result).get("result"))

    async def _enumerate_dom(self, ctx: InvokeContext) -> dict[str, object]:
        """通过 ``browser.evaluate`` 执行 :data:`_DOM_ENUM_JS` 枚举表单 + 链接。"""
        result = await self._mcp.invoke(
            explicit_provider=_PROVIDER,
            tool="browser.evaluate",
            arguments={"expression": _DOM_ENUM_JS},
            ctx=ctx,
        )
        payload = _eval_payload(result).get("result")
        return payload if isinstance(payload, dict) else {}

    # ------------------------------------------------------------------

    def _tag(self, *parts: str) -> list[str]:
        prefix = self._options.tag_prefix
        tags = list(parts)
        return [f"{prefix}{t}" for t in tags] if prefix else tags

    def _smoke_case(self, url: str, console_errors: list[object]) -> TestCaseDraft:
        path = urlparse(url).path or "/"
        steps = [
            TestStepDraft(
                order=1,
                action=f"Navigate to {url}",
                expected="Page loads (HTTP 200, document ready)",
                code=(
                    "result = await mcp.browser.navigate("
                    f"url={url!r}, wait_until='networkidle')\n"
                    "assert result.ok"
                ),
                mcp_provider=_PROVIDER,
                target_kind=TargetKind.FE_WEB,
                data={"url": url},
            ),
            TestStepDraft(
                order=2,
                action="Assert no console errors",
                expected="Console error buffer is empty",
                code=(
                    "errors = await mcp.browser.evaluate(expression="
                    f"{_CONSOLE_ERRORS_JS!r})\n"
                    "assert not errors.get('result'), errors"
                ),
                mcp_provider=_PROVIDER,
                target_kind=TargetKind.FE_WEB,
                data={"expression": _CONSOLE_ERRORS_JS},
            ),
        ]
        return TestCaseDraft(
            name=f"Smoke: {path}",
            description=f"Auto-generated smoke check for {url} (navigate + console-error assertion).",
            priority=Priority.P2,
            source=CaseSource.HEURISTIC_CRAWL,
            target_kind=TargetKind.FE_WEB,
            tags=self._tag("smoke", "crawler"),
            generated_from={
                "case_kind": "smoke",
                "url": url,
                "console_errors_at_generation": len(console_errors),
            },
            steps=steps,
        )

    def _form_case(self, url: str, form: dict[str, object], index: int) -> TestCaseDraft:
        fields = _as_list(form.get("fields"))
        form_id = form.get("id")
        label = str(form_id) if isinstance(form_id, str) and form_id else f"form-{index + 1}"
        submit_selector = form.get("submit_selector")
        submit = (
            str(submit_selector)
            if isinstance(submit_selector, str) and submit_selector
            else "form button[type=submit]"
        )

        steps: list[TestStepDraft] = [
            TestStepDraft(
                order=1,
                action=f"Navigate to {url}",
                expected="Form page loads",
                code=(
                    "result = await mcp.browser.navigate("
                    f"url={url!r}, wait_until='networkidle')\n"
                    "assert result.ok"
                ),
                mcp_provider=_PROVIDER,
                target_kind=TargetKind.FE_WEB,
                data={"url": url},
            )
        ]

        order = 2
        for field in fields:
            if not isinstance(field, dict):
                continue
            selector = field.get("selector")
            if not isinstance(selector, str) or not selector:
                continue
            field_type = str(field.get("type") or "text")
            value = self._fake_for_field(field_type)
            steps.append(
                TestStepDraft(
                    order=order,
                    action=f"Fill {selector} ({field_type})",
                    expected="Field accepts input",
                    code=(f"await mcp.browser.type(selector={selector!r}, text={value!r})"),
                    mcp_provider=_PROVIDER,
                    target_kind=TargetKind.FE_WEB,
                    data={"selector": selector, "type": field_type, "value": value},
                )
            )
            order += 1

        steps.append(
            TestStepDraft(
                order=order,
                action=f"Submit form via {submit}",
                expected="Form submits (navigation or success indicator)",
                code=(
                    f"await mcp.browser.click(selector={submit!r})\n"
                    "await mcp.browser.wait_for(state='networkidle')"
                ),
                mcp_provider=_PROVIDER,
                target_kind=TargetKind.FE_WEB,
                data={"submit_selector": submit},
            )
        )

        return TestCaseDraft(
            name=f"Form: {label} @ {urlparse(url).path or '/'}",
            description=f"Auto-generated form-fill case for {label} on {url} (Faker-seeded).",
            priority=Priority.P2,
            source=CaseSource.HEURISTIC_CRAWL,
            target_kind=TargetKind.FE_WEB,
            tags=self._tag("form", "crawler"),
            generated_from={
                "case_kind": "form",
                "url": url,
                "form_id": label,
                "field_count": len([f for f in fields if isinstance(f, dict)]),
            },
            steps=steps,
        )

    # ------------------------------------------------------------------

    def _fake_for_field(self, field_type: str) -> str:
        """把 HTML 字段类型映射为 Faker 生成的值（确定性）。"""
        kind = field_type.lower()
        if kind == "email":
            return self._faker.email()
        if kind == "password":
            return self._faker.password(length=12)
        if kind == "tel":
            return self._faker.phone_number()
        if kind in {"number", "range"}:
            return str(self._faker.random_int(min=1, max=100))
        if kind == "date":
            return self._faker.date()
        if kind == "url":
            return self._faker.url()
        if kind in {"text", "textarea", "search"}:
            return self._faker.sentence(nb_words=3)
        return self._faker.word()


def _as_list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _eval_payload(result: object) -> dict[str, object]:
    """把 :class:`McpToolResult` 规范化成 eval 负载 dict。

    优先取 ``.output``（已是结构化的），否则把 ``.stdout`` 当 JSON 解析。
    非 dict 的普通 JSON 值会被包成 ``{"result": value}``，使调用方
    始终可以读 ``payload["result"]``。
    """
    output = getattr(result, "output", None)
    if isinstance(output, dict) and output:
        return output if "result" in output else {"result": output}
    stdout = getattr(result, "stdout", "") or ""
    if stdout:
        try:
            parsed = json.loads(stdout)
        except (ValueError, TypeError):
            return {"result": stdout}
        return parsed if isinstance(parsed, dict) and "result" in parsed else {"result": parsed}
    return {}
