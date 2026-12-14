"""黑盒引擎的可序列化数据模型。

所有结构都通过普通 JSON 往返（``to_json``/``from_json``），因此同一份发现产物
可以喂给 Zero 的确定性生成器、MCP 工具，以及（可选地）作为 LLM 的推理上下文。
只依赖标准库。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# --------------------------------------------------------------------------- #
# DOM 元素
# --------------------------------------------------------------------------- #


@dataclass
class ElementInfo:
    """从实时 DOM 捕获的一个交互元素。

    携带选择器策略可以排序的所有属性 —— 即使应用完全没有 ``data-testid``
    约定，该元素依然可被定位。
    """

    tag: str = ""
    kind: str = ""  # 取值：input | button | link | select | textarea | checkbox | radio
    testid: str = ""  # data-testid | data-cy | data-test（取最先找到的）
    testid_attr: str = ""  # 由哪个属性承载
    role: str = ""  # 显式 role 属性或隐式角色（button/link/...）
    aria_label: str = ""
    label: str = ""  # 关联 <label> 的文本
    placeholder: str = ""
    name: str = ""
    input_type: str = ""
    autocomplete: str = ""
    text: str = ""  # 可见文本（按钮/链接）
    dom_id: str = ""
    href: str = ""
    css: str = ""  # 较稳定的 CSS 路径兜底
    required: bool = False
    frame_selector: str = ""  # 所属 iframe/frame 的选择器
    is_multiple: bool = False  # 例如多文件上传或多选
    accept: str = ""  # 文件输入的 accept 模式
    tooltip: str = ""  # title、data-original-title 等
    icon_hint: str = ""  # 图标 class / 动作，例如 [icon:search]
    is_icon_only: bool = False  # 按钮有图标/提示但无文本

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_json(raw: dict[str, Any]) -> ElementInfo:
        known = {f for f in ElementInfo.__dataclass_fields__}
        return ElementInfo(**{k: v for k, v in raw.items() if k in known})


# --------------------------------------------------------------------------- #
# 登录
# --------------------------------------------------------------------------- #


@dataclass
class LoginForm:
    """识别到的登录表单 —— 各部分对应定位器表达式（Playwright, python）。"""

    route: str = ""
    username: str = ""  # 定位器表达式，例如 page.get_by_label("Email")
    password: str = ""
    submit: str = ""
    remember: str = ""
    error: str = ""  # 错误区域定位器（未观察到时可能为空）
    captcha_input: str = ""
    captcha_image: str = ""

    def found(self) -> bool:
        return bool(self.username and self.password and self.submit)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_json(raw: dict[str, Any]) -> LoginForm:
        known = {f for f in LoginForm.__dataclass_fields__}
        return LoginForm(**{k: v for k, v in raw.items() if k in known})


# --------------------------------------------------------------------------- #
# 页面
# --------------------------------------------------------------------------- #

PAGE_PATTERNS = (
    "login",
    "dashboard",
    "list",
    "detail",
    "form",
    "modal",
    "empty",
    "error",
    "forbidden",
    "not_found",
    "blank",
    "unknown",
)


@dataclass
class PageInfo:
    """爬取到的一条路由及其摘要 + 证据指针。"""

    route: str
    url: str = ""
    title: str = ""
    pattern: str = "unknown"  # 属于 PAGE_PATTERNS 之一
    protected: bool = False
    depth: int = 0
    inputs: list[ElementInfo] = field(default_factory=list)
    buttons: list[ElementInfo] = field(default_factory=list)
    links: list[ElementInfo] = field(default_factory=list)
    nav_routes: list[str] = field(default_factory=list)  # 此处发现的内部 href
    testids: list[str] = field(default_factory=list)
    has_table: bool = False
    row_locator: str = ""  # 检测到列表/表格时的重复行定位器
    has_form: bool = False
    has_modal: bool = False
    search_locator: str = ""
    pagination_locator: str = ""
    console_errors: list[str] = field(default_factory=list)
    network_errors: list[str] = field(default_factory=list)
    screenshot: str = ""  # 证据路径
    blank: bool = False
    visible_text_sample: str = ""
    has_captcha: bool = False
    captcha_input_selector: str = ""
    captcha_image_selector: str = ""
    captcha_type: str = "auto"
    refresh_target: str = ""
    landmark_text: str = ""

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["inputs"] = [e.to_json() for e in self.inputs]
        d["buttons"] = [e.to_json() for e in self.buttons]
        d["links"] = [e.to_json() for e in self.links]
        return d

    @staticmethod
    def from_json(raw: dict[str, Any]) -> PageInfo:
        known = {f for f in PageInfo.__dataclass_fields__}
        data = {k: v for k, v in raw.items() if k in known}
        for key in ("inputs", "buttons", "links"):
            data[key] = [ElementInfo.from_json(e) for e in raw.get(key, [])]
        return PageInfo(**data)


# --------------------------------------------------------------------------- #
# 发现结果（引擎的核心产物）
# --------------------------------------------------------------------------- #


@dataclass
class LoginProbe:
    """发现过程中真正执行登录的结果。"""

    attempted: bool = False
    success: bool = False
    landed_route: str = ""
    error_locator: str = ""  # 探测失败时观察到的错误区域
    detail: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_json(raw: dict[str, Any]) -> LoginProbe:
        known = {f for f in LoginProbe.__dataclass_fields__}
        return LoginProbe(**{k: v for k, v in raw.items() if k in known})


@dataclass
class ApiCallInfo:
    """爬取过程中拦截到的 REST API 调用（Dual Crawling - Pilar 6）。"""

    url: str = ""
    method: str = "GET"
    status: int = 200
    resource_type: str = "fetch"  # 取值：fetch | xhr
    route: str = ""
    request_body: str = ""
    response_body: str = ""
    timestamp: float = 0.0

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_json(raw: dict[str, Any]) -> ApiCallInfo:
        known = {f for f in ApiCallInfo.__dataclass_fields__}
        return ApiCallInfo(**{k: v for k, v in raw.items() if k in known})


@dataclass
class DiscoveryResult:
    base_url: str = ""
    login: LoginForm | None = None
    login_probe: LoginProbe = field(default_factory=LoginProbe)
    pages: list[PageInfo] = field(default_factory=list)
    skipped_routes: list[str] = field(default_factory=list)  # safeMode / 已排除
    errors: list[str] = field(default_factory=list)
    storage_state_path: str = ""
    intercepted_api_calls: list[ApiCallInfo] = field(default_factory=list)

    def page(self, route: str) -> PageInfo | None:
        for p in self.pages:
            if p.route == route:
                return p
        return None

    def to_json(self) -> dict[str, Any]:
        return {
            "baseUrl": self.base_url,
            "login": self.login.to_json() if self.login else None,
            "loginProbe": self.login_probe.to_json(),
            "pages": [p.to_json() for p in self.pages],
            "skippedRoutes": self.skipped_routes,
            "errors": self.errors,
            "storageStatePath": self.storage_state_path,
            "interceptedApiCalls": [c.to_json() for c in self.intercepted_api_calls],
        }

    @staticmethod
    def from_json(raw: dict[str, Any]) -> DiscoveryResult:
        return DiscoveryResult(
            base_url=str(raw.get("baseUrl", "")),
            login=LoginForm.from_json(raw["login"]) if raw.get("login") else None,
            login_probe=LoginProbe.from_json(raw.get("loginProbe", {})),
            pages=[PageInfo.from_json(p) for p in raw.get("pages", [])],
            skipped_routes=list(raw.get("skippedRoutes", [])),
            errors=list(raw.get("errors", [])),
            storage_state_path=str(raw.get("storageStatePath", "")),
            intercepted_api_calls=[
                ApiCallInfo.from_json(c) for c in raw.get("interceptedApiCalls", [])
            ],
        )


# --------------------------------------------------------------------------- #
# 配置（divine.config.json 的 "ui" 段）
# --------------------------------------------------------------------------- #


@dataclass
class BlackboxAuth:
    strategy: str = "form"
    login_url: str = "/login"
    username: str = ""
    password: str = ""


@dataclass
class BlackboxCrawl:
    max_depth: int = 3
    max_routes: int = 30
    max_actions_per_page: int = 20
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    safe_mode: bool = True
    # 校验辅助：假定应用没有 data-testid 约定，以便
    # 让各启发式档位（role/label/placeholder/name/text）都被走到。
    ignore_testids: bool = False


@dataclass
class BlackboxSelectors:
    """可选的手工覆盖 —— 定位器表达式或裸 CSS。"""

    login_username: str = ""
    login_password: str = ""
    login_submit: str = ""


@dataclass
class BlackboxTestGeneration:
    include_smoke: bool = True
    include_auth: bool = True
    include_navigation: bool = True
    include_forms: bool = True
    include_tables: bool = True
    allow_mutation: bool = False


@dataclass
class BlackboxUiConfig:
    mode: str = "blackbox"
    target_url: str = ""
    auth: BlackboxAuth = field(default_factory=BlackboxAuth)
    crawl: BlackboxCrawl = field(default_factory=BlackboxCrawl)
    selectors: BlackboxSelectors = field(default_factory=BlackboxSelectors)
    test_generation: BlackboxTestGeneration = field(default_factory=BlackboxTestGeneration)
    headed: bool = False
    record_video: bool = True
    storage_state_path: str = ""

    @staticmethod
    def from_raw(raw: dict[str, Any]) -> BlackboxUiConfig:
        auth = raw.get("auth") or {}
        crawl = raw.get("crawl") or {}
        selectors = raw.get("selectors") or {}
        gen = raw.get("testGeneration") or {}
        return BlackboxUiConfig(
            mode=str(raw.get("mode", "blackbox")),
            target_url=str(raw.get("targetUrl", "")).rstrip("/"),
            auth=BlackboxAuth(
                strategy=str(auth.get("strategy", "form")),
                login_url=str(auth.get("loginUrl", "/login")),
                username=str(auth.get("username", "")),
                password=str(auth.get("password", "")),
            ),
            crawl=BlackboxCrawl(
                max_depth=int(crawl.get("maxDepth", 3)),
                max_routes=int(crawl.get("maxRoutes", 30)),
                max_actions_per_page=int(crawl.get("maxActionsPerPage", 20)),
                include=[str(x) for x in crawl.get("include", [])],
                exclude=[str(x) for x in crawl.get("exclude", [])],
                safe_mode=bool(crawl.get("safeMode", True)),
                ignore_testids=bool(crawl.get("ignoreTestIds", False)),
            ),
            selectors=BlackboxSelectors(
                login_username=str(selectors.get("loginUsername", "")),
                login_password=str(selectors.get("loginPassword", "")),
                login_submit=str(selectors.get("loginSubmit", "")),
            ),
            test_generation=BlackboxTestGeneration(
                include_smoke=bool(gen.get("includeSmoke", True)),
                include_auth=bool(gen.get("includeAuth", True)),
                include_navigation=bool(gen.get("includeNavigation", True)),
                include_forms=bool(gen.get("includeForms", True)),
                include_tables=bool(gen.get("includeTables", True)),
                allow_mutation=bool(gen.get("allowMutation", False)),
            ),
            headed=bool(raw.get("headed", False)),
            record_video=bool(raw.get("recordVideo", True)),
            storage_state_path=str(raw.get("storageStatePath", raw.get("storage_state_path", ""))),
        )
