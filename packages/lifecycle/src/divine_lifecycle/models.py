"""Divine 测试生命周期的领域模型。

刻意使用普通 ``dataclasses``（而非 Pydantic）：生命周期核心以 CLI / MCP 子进程
形式运行，只依赖标准库，这样它能在不拖入 API 栈的情况下驱动*任何*目标项目。
所有结构都完整标注类型（mypy strict，不用 ``Any``），并通过 :func:`to_jsonable`
与 JSON 互相序列化。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Mode(StrEnum):
    """生命周期驱动目标应用的哪一侧。"""

    BACKEND = "backend"
    FRONTEND = "frontend"


class TestOutcome(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    ERROR = "ERROR"


class Priority(StrEnum):
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class TestingApproach(StrEnum):
    BLACK_BOX = "BLACK_BOX"
    GRAY_BOX = "GRAY_BOX"
    WHITE_BOX = "WHITE_BOX"


class TestLevel(StrEnum):
    UNIT = "UNIT"
    COMPONENT = "COMPONENT"
    INTEGRATION = "INTEGRATION"
    SYSTEM = "SYSTEM"
    E2E = "E2E"


# --------------------------------------------------------------------------- #
# 代码分析
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Endpoint:
    """被测后端中单个被发现的 HTTP 端点。"""

    method: str  # 取值：GET / POST / PUT / DELETE / PATCH
    path: str  # 例如 /api/products/:id（完整路径，含挂载前缀）
    auth_required: bool
    source_file: str  # 发现该路由的仓库相对路径，或规约名
    handler: str = ""  # 可还原时的 controller/handler 名
    summary: str = ""
    # 无仓库模式：从 OpenAPI/Postman 解析出的示例请求体，使后端
    # 导出器无需项目的 Zod schema 也能构造合法创建载荷。
    request_example: dict[str, object] | None = None


@dataclass(frozen=True)
class Page:
    """单个被发现的前端页面/路由。"""

    route: str  # 例如 /products/:id
    name: str  # 组件名，例如 ProductFormPage
    protected: bool
    source_file: str


@dataclass
class CodeSummary:
    """单个目标项目的静态分析结果（``code_summary``）。"""

    project_name: str
    mode: Mode
    tech_stack: list[str] = field(default_factory=list)
    endpoints: list[Endpoint] = field(default_factory=list)
    pages: list[Page] = field(default_factory=list)
    features: list[str] = field(default_factory=list)
    auth_flow: str = ""  # 探测到时的简短人类可读描述


# --------------------------------------------------------------------------- #
# PRD 与测试计划
# --------------------------------------------------------------------------- #
@dataclass
class PrdFeature:
    name: str
    description: str
    user_flows: list[str] = field(default_factory=list)


@dataclass
class Prd:
    """归一化后的产品需求文档 —— 对应 ``standard_prd`` 产物。"""

    project: str
    date: str
    prepared_by: str
    product_overview: str
    core_goals: list[str]
    features: list[PrdFeature]


@dataclass
class PlanStep:
    type: str  # 取值："action" | "assertion"
    description: str


@dataclass
class PlanCase:
    """生成的测试计划中的一条（作为事实来源的测试用例）。"""

    id: str  # TC001 ...
    title: str  # snake 形式/句式标题
    description: str
    category: str
    priority: Priority
    steps: list[PlanStep] = field(default_factory=list)
    # 指回来源的可追溯信息（Goal 8 —— 不允许假测试）。
    source_ref: str = ""  # 例如 "POST /api/products" 或 "page:/products/new"
    automation_file: str = ""  # 导出的 TCxxx.py 文件名
    tags: list[str] = field(default_factory=list)  # 例如增强用例为 ["llm"]
    testing_approach: TestingApproach = TestingApproach.BLACK_BOX
    test_level: TestLevel = TestLevel.E2E
    framework: str = ""
    strategy_ref: str = ""


# --------------------------------------------------------------------------- #
# 执行结果
# --------------------------------------------------------------------------- #
@dataclass
class StepResult:
    """记录下来的每步结果（驱动 Web 端 Steps 面板）。"""

    index: int
    type: str  # 取值："action" | "assertion"
    description: str
    status: TestOutcome
    duration_ms: int = 0
    screenshot_path: str = ""  # 每步截图（前端）—— "Preview: Step N"


@dataclass
class TestResult:
    test_id: str
    title: str
    description: str
    status: TestOutcome
    duration_ms: int
    error: str = ""
    automation_file: str = ""
    artifacts: list[str] = field(default_factory=list)
    # 捕获的子进程输出（尾部截断）—— 作为运行日志行发布。
    stdout: str = ""
    stderr: str = ""
    # Phase 2 —— 丰富录制（从每个测试的旁车 JSON 收集）。
    steps: list[StepResult] = field(default_factory=list)
    video_path: str = ""
    screenshot_path: str = ""
    testing_approach: TestingApproach = TestingApproach.BLACK_BOX
    test_level: TestLevel = TestLevel.E2E
    framework: str = ""


@dataclass
class RunSummary:
    project: str
    mode: Mode
    base_url: str
    total: int
    passed: int
    failed: int
    skipped: int
    errored: int
    duration_ms: int
    results: list[TestResult] = field(default_factory=list)
    server_started: bool = False
    ready: bool = False
    ready_detail: str = ""
    startup_log_tail: str = ""
    coverage: dict[str, object] | None = None
