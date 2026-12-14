"""生成器输入 + 分类 schema（M2 Task 1）。

这些是规则型目标分类器（:mod:`divine_agent.generators.classifier`）与
``POST /generators/classify`` 端点共享的线上/DTO 类型。
``TargetKind`` **不** 在这里重定义 —— 它是
:mod:`divine_shared.domain.enums` 中唯一的规范枚举（与 Postgres ENUM 1:1 对应）；我们复用它。
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from divine_shared.domain.enums import CaseSource, Priority, TargetKind


class GenerationInputKind(StrEnum):
    URL = "url"
    FILE_CONTENT = "file_content"
    RAW_TEXT = "raw_text"


class GenerationInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, populate_by_name=True)

    kind: GenerationInputKind
    value: Annotated[str, Field(min_length=1, max_length=2_000_000)]
    content_type_hint: str | None = None
    filename: str | None = None


class RecommendedStrategy(StrEnum):
    OPENAPI_GENERATOR = "openapi-generator"
    URL_CRAWLER = "url-crawler"
    RECORDER = "recorder"
    URL_SEMANTIC = "url-semantic"  # 需要 LLM
    MCP_DISCOVERY = "mcp-discovery"  # 需要 LLM
    PRD_PARSING = "prd-parsing"  # 需要 LLM


class RecommendedMcp(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str | None = None  # 没有已注册服务商匹配该名称时为 null
    name: str  # 例如 "api-http-mcp"


class StrategyAlternative(BaseModel):
    strategy: RecommendedStrategy
    requires_llm: bool = True


class ClassificationResult(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    target_kind: TargetKind
    confidence: Annotated[float, Field(ge=0.0, le=1.0)]
    recommended_mcp: RecommendedMcp
    recommended_strategy: RecommendedStrategy
    alternatives: list[StrategyAlternative] = Field(default_factory=list)
    rationale: str


# ---------------------------------------------------------------------------
# M2 Task 2 —— 确定性 OpenAPI 生成器 I/O
# ---------------------------------------------------------------------------
#
# ``POST /generators/openapi`` 摄入 OpenAPI 3.0 spec（按 URL 或内联
# 内容），并以 SSE 流式返回每个操作对应的契约 :class:`TestCaseDraft`。
# 生成器是纯规则（**无 LLM**）。``source`` / ``priority`` 复用规范的
# :mod:`divine_shared.domain.enums` 枚举 —— 它们绝不在这里重定义。


class OpenApiGeneratorOptions(BaseModel):
    """按请求控制生成器产出哪些用例类型的开关。

    默认产出完整的确定性套件；调用方可以关掉某些类别
    以让生成的套件聚焦（例如只留契约）。``tags_filter`` 把
    生成限制在至少带一个所列 OpenAPI tag 的操作上。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    include_negative_auth: bool = True
    include_schema_validation: bool = True
    include_required_field_tests: bool = True
    include_boundary_tests: bool = True
    include_rate_limit_tests: bool = True
    # M3-8：工作区有活跃 LLM 时，额外提出边界用例
    # （边界 / 模糊 / 负向），叠加在确定性契约套件之上。
    # 未配置 LLM 时忽略（优雅 ZERO 降级）。
    include_llm_edge_cases: bool = False
    tag_prefix: str | None = None
    tags_filter: list[str] = Field(default_factory=list)
    auth_profile_id: str | None = None
    max_cases_per_operation: Annotated[int, Field(ge=1, le=100)] = 20
    base_url_override: str | None = None


class OpenApiGenerateRequest(BaseModel):
    """生成请求：``spec_url`` / ``spec_content`` 二者恰好其一。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    target_suite_id: Annotated[str, Field(min_length=1)]
    spec_url: str | None = None
    spec_content: str | None = None
    options: OpenApiGeneratorOptions = Field(default_factory=OpenApiGeneratorOptions)


class TestStepDraft(BaseModel):
    """一个合成步骤 —— ``code`` 是执行器可运行的 Python（不用 LLM）。"""

    __test__ = False  # 不是 pytest 测试类（名字以 "Test" 开头）

    order: int
    action: str
    expected: str
    code: str
    mcp_provider: str
    target_kind: TargetKind
    data: dict[str, object] | None = None


class TestCaseDraft(BaseModel):
    """一个生成的测试用例，以 DRAFT :class:`TestCase` 持久化。"""

    __test__ = False  # 不是 pytest 测试类（名字以 "Test" 开头）

    name: str
    description: str
    priority: Priority = Priority.P2
    source: CaseSource
    target_kind: TargetKind
    tags: list[str] = Field(default_factory=list)
    generated_from: dict[str, object] = Field(default_factory=dict)
    steps: list[TestStepDraft]


# ---------------------------------------------------------------------------
# M2 Task 3 —— 启发式 URL 爬虫生成器 I/O
# ---------------------------------------------------------------------------
#
# ``POST /generators/crawler`` 驱动 ``playwright-mcp`` 从起始 URL 起对站点做 BFS，
# 为每个访问过的页面产出一条「导航 → 无 console 错误」冒烟用例，并
# （可选）为每个发现的 ``<form>`` 产出一条表单填写用例，字段值由 Faker 播种
# 生成。纯启发式；MCP 执行由 API 按就绪状态门禁。
# 生成的用例复用规范的 :class:`CaseSource.HEURISTIC_CRAWL` +
# :class:`TargetKind.FE_WEB`；它们绝不在这里重定义。


class CrawlerAuthConfig(BaseModel):
    """可选的爬取前认证。``kind="none"``（默认）跳过认证。

    爬虫本身目前不执行登录 —— 该配置记录在
    :class:`~divine_db.models.generator_run.GeneratorRun` 上以备溯源，并
    透传进生成的用例，使后续执行可以重放该认证上下文。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    kind: Literal["none", "cookie", "bearer", "form"] = "none"
    login_url: str | None = None
    cookie: str | None = None
    token: str | None = None
    credentials: dict[str, str] | None = None


class CrawlerOptions(BaseModel):
    """按请求的爬取边界 + 产出开关。

    ``max_depth`` / ``max_pages`` 限制 BFS，使大站点不会失控；
    ``same_origin_only`` 从待访问前沿中丢弃非同源链接；
    ``include_form_cases`` 开关逐个 ``<form>`` 的填写用例。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    max_depth: Annotated[int, Field(ge=1, le=5)] = 2
    max_pages: Annotated[int, Field(ge=1, le=200)] = 20
    same_origin_only: bool = True
    faker_locale: str = "en_US"
    tag_prefix: str | None = None
    include_form_cases: bool = True


class CrawlerGenerateRequest(BaseModel):
    """爬取请求：目标套件 + 起始 URL + 边界/认证。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    target_suite_id: Annotated[str, Field(min_length=1)]
    start_url: Annotated[str, Field(min_length=1)]
    auth: CrawlerAuthConfig = Field(default_factory=CrawlerAuthConfig)
    options: CrawlerOptions = Field(default_factory=CrawlerOptions)


class PrdGenerateRequest(BaseModel):
    """LLM 驱动的 PRD 生成（M3-6）；需要已校验的工作区 LLM。

    ``prd_text`` 是需求 / 用户故事 / 自由文本。代理从中抽取
    故事，并起草 happy path + 边界用例。``default_target_kind`` 决定
    步骤的默认 ``mcp_provider``（步骤是代理式的 —— 代码在执行时翻译，
    M3-10）。``seed`` 为可复现性而透传（M3-5）。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    target_suite_id: Annotated[str, Field(min_length=1)]
    prd_text: Annotated[str, Field(min_length=1, max_length=200_000)]
    default_target_kind: TargetKind = TargetKind.CUSTOM
    seed: int | None = None
    max_cases: Annotated[int, Field(ge=1, le=100)] = 20


class UrlSemanticGenerateRequest(BaseModel):
    """LLM 驱动的语义 URL 生成（M3-7）；需要已校验的工作区 LLM。

    把自然语言的 ``intent``（"checkout flow"）拆解为针对 ``url`` 的 FE_WEB
    旅程用例。步骤是由 ``playwright-mcp`` 驱动的代理式浏览器动作
    （代码在执行时翻译，M3-10）。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    target_suite_id: Annotated[str, Field(min_length=1)]
    url: Annotated[str, Field(min_length=1)]
    intent: Annotated[str, Field(min_length=1, max_length=2_000)]
    seed: int | None = None
    max_cases: Annotated[int, Field(ge=1, le=100)] = 20


class McpDiscoveryGenerateRequest(BaseModel):
    """LLM 驱动的 MCP 工具发现生成（M3-9）；需要 LLM 就绪。

    按 id 指向一个已注册的 MCP 服务商；代理探查其持久化的
    工具目录，并提出契约用例（每个工具 happy + negative）。步骤
    是代理式的（代码在执行时翻译，M3-10）。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    target_suite_id: Annotated[str, Field(min_length=1)]
    mcp_provider_id: Annotated[str, Field(min_length=1)]
    seed: int | None = None
    max_cases: Annotated[int, Field(ge=1, le=100)] = 20


class GeneratorRunResponse(BaseModel):
    """终态 SSE ``complete`` 载荷 + 同步执行摘要。"""

    generator_run_id: str
    target_suite_id: str
    cases_created: int
    public_ids: list[str]
    duration_ms: int


class GeneratorSseEvent(BaseModel):
    """一帧 Server-Sent Event。``kind`` 即 SSE 的 ``event:`` 字段。"""

    kind: Literal["progress", "case", "complete", "error"]
    data: dict[str, object]


# ---------------------------------------------------------------------------
# M2 Task 4 —— 实时浏览器录制器 I/O
# ---------------------------------------------------------------------------
#
# ``POST /generators/recorder/sessions`` 开启一个实时 Playwright-MCP 录制
# 会话；事件经 WS 网关（``recorder:<id>`` 频道）流式推送，
# ``POST .../finalize`` 把捕获的事件日志转换成一个 DRAFT
# :class:`TestCase`（``source=RECORDER``、``target_kind=FE_WEB``）。纯
# 确定性的事件→步骤映射；MCP 会话本身由就绪状态门禁。


class RecorderSessionStartRequest(BaseModel):
    """``POST /generators/recorder/sessions`` 的请求体。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: Annotated[str, Field(min_length=1)]
    start_url: Annotated[str, Field(min_length=1)]
    mcp_provider: str = "playwright-mcp"


class RecorderSessionStartResponse(BaseModel):
    """200 响应体 —— 会话 id + 用于订阅实时事件的 WS 房间。"""

    session_id: str
    ws_room: str
    browser_url: str | None = None
    is_headed: bool = False
    workspace_id: str = ""
    expires_at: datetime


class RecorderEventKind(StrEnum):
    NAVIGATE = "navigate"
    CLICK = "click"
    TYPE = "type"
    ASSERT = "assert"
    NETWORK = "network"
    SELECT = "select"
    UPLOAD = "upload"
    SOLVE_CAPTCHA = "solve_captcha"


class RecorderEvent(BaseModel):
    """一次捕获的交互。``masked`` 标记密码类 ``type`` 输入。

    对 ``NETWORK`` 事件，``network`` 携带
    ``{"status": int, "url": str, "method": str}``；4xx/5xx 状态在
    定稿时会变成一条自动断言步骤。
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    kind: RecorderEventKind
    timestamp: datetime
    url: str | None = None
    selector: str | None = None
    frame_selector: str | None = None
    text: str | None = None
    masked: bool = False
    assertion: dict[str, object] | None = None
    network: dict[str, object] | None = None
    data: dict[str, object] | None = None


class RecorderFinalizeRequest(BaseModel):
    """``POST .../finalize`` 的请求体 —— 新用例持久化到哪里、怎么持久化。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    target_suite_id: str | None = None
    name: str | None = None
    priority: Literal["P0", "P1", "P2", "P3"] = "P2"
    description: str | None = None
    events: list[dict[str, object]] | None = None


class RecorderSyncRequest(BaseModel):
    """``PUT .../sync`` 的请求体 —— 用过滤/合并后的事件替换已捕获事件。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    events: list[dict[str, object]] = Field(default_factory=list)
