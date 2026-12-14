"""Divine 的全部领域枚举（docs/DATA_MODEL.md §6）。

使用 Python ``StrEnum``（3.11+），使值在 JSON 上序列化为普通字符串，并
通过 SQLAlchemy ``Enum(..., name=...)`` 与 Postgres ``ENUM`` 类型 1:1 对应。

``Tier`` 与 ``AutonomyLevel`` 的权威定义留在 ``divine_core.capabilities``
（能力解析器拥有它们）；在此再导出，使数据层
对它引用的每个枚举只有一个 import 点。**不要** 重定义它们。
"""

from __future__ import annotations

from enum import StrEnum

from divine_core.capabilities import AutonomyLevel, LlmStatus

__all__ = [
    "AgentSessionKind",
    "ArtifactKind",
    "AutonomyLevel",
    "CaseSource",
    "CaseStatus",
    "DefectStatus",
    "DiagnosisKind",
    "DocumentKind",
    "IntegrationKind",
    "LlmStatus",
    "McpTransport",
    "MessageRole",
    "Priority",
    "Role",
    "RunStatus",
    "RunTrigger",
    "Severity",
    "StepOutcome",
    "TargetKind",
    "TestLevel",
    "TestStrategyStatus",
    "TestingApproach",
]


class Role(StrEnum):
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    QA = "QA"
    VIEWER = "VIEWER"


class CaseSource(StrEnum):
    MANUAL = "MANUAL"
    AI = "AI"
    MCP = "MCP"
    IMPORT = "IMPORT"
    RECORDER = "RECORDER"
    HEURISTIC_CRAWL = "HEURISTIC_CRAWL"


class Priority(StrEnum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class CaseStatus(StrEnum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    # 复测变更检测：最新一次 MCP 生成不再产出这个
    # 用例（场景从应用里消失了）。重新导入会把它翻回 ACTIVE。
    STALE = "STALE"
    DEPRECATED = "DEPRECATED"
    ARCHIVED = "ARCHIVED"


class RunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PASS = "PASS"
    FAIL = "FAIL"
    CANCELLED = "CANCELLED"
    ERROR = "ERROR"
    INTERRUPTED = "INTERRUPTED"


class RunTrigger(StrEnum):
    MANUAL = "MANUAL"
    SCHEDULED = "SCHEDULED"
    CI_PUSH = "CI_PUSH"
    CI_PR = "CI_PR"
    WEBHOOK = "WEBHOOK"
    AGENT = "AGENT"


class StepOutcome(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    SKIP = "SKIP"
    ERROR = "ERROR"
    PENDING = "PENDING"


class ArtifactKind(StrEnum):
    SCREENSHOT = "SCREENSHOT"
    HAR = "HAR"
    DOM_SNAPSHOT = "DOM_SNAPSHOT"
    VIDEO = "VIDEO"
    CONSOLE_LOG = "CONSOLE_LOG"
    TRACE = "TRACE"
    COVERAGE_REPORT = "COVERAGE_REPORT"
    CUSTOM = "CUSTOM"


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


class TestStrategyStatus(StrEnum):
    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    SUPERSEDED = "SUPERSEDED"


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class DefectStatus(StrEnum):
    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"
    WONT_FIX = "WONT_FIX"


class IntegrationKind(StrEnum):
    GITHUB = "GITHUB"
    GITLAB = "GITLAB"
    JENKINS = "JENKINS"
    JIRA = "JIRA"
    LINEAR = "LINEAR"
    SLACK = "SLACK"
    MCP_BROWSER_USE = "MCP_BROWSER_USE"
    MCP_PLAYWRIGHT = "MCP_PLAYWRIGHT"
    MCP_CUSTOM = "MCP_CUSTOM"
    OPENAPI = "OPENAPI"
    # OSS 转向新增
    MCP_API = "MCP_API"
    MCP_POSTGRES = "MCP_POSTGRES"
    MCP_KUBERNETES = "MCP_KUBERNETES"
    MCP_GRAPHQL = "MCP_GRAPHQL"
    MCP_GRPC = "MCP_GRPC"
    MCP_APPIUM = "MCP_APPIUM"
    MCP_MONGO = "MCP_MONGO"
    MCP_MYSQL = "MCP_MYSQL"


class AgentSessionKind(StrEnum):
    GENERATION = "GENERATION"
    EXECUTION = "EXECUTION"
    DIAGNOSIS = "DIAGNOSIS"
    CONVERSATION = "CONVERSATION"
    STRATEGY = "STRATEGY"


class MessageRole(StrEnum):
    USER = "USER"
    AGENT = "AGENT"
    SYSTEM = "SYSTEM"
    TOOL = "TOOL"


class DocumentKind(StrEnum):
    PRD = "PRD"
    OPENAPI = "OPENAPI"
    URL_CRAWL = "URL_CRAWL"
    LINEAR_ISSUE = "LINEAR_ISSUE"
    NOTION_PAGE = "NOTION_PAGE"
    CUSTOM = "CUSTOM"


class TargetKind(StrEnum):
    BE_REST = "BE_REST"
    BE_GRAPHQL = "BE_GRAPHQL"
    BE_GRPC = "BE_GRPC"
    FE_WEB = "FE_WEB"
    FE_MOBILE = "FE_MOBILE"
    FE_DESKTOP = "FE_DESKTOP"
    DATA = "DATA"
    INFRA = "INFRA"
    CUSTOM = "CUSTOM"


class DiagnosisKind(StrEnum):
    REGRESSION = "REGRESSION"
    FLAKE = "FLAKE"
    INFRA = "INFRA"
    SPEC_DRIFT = "SPEC_DRIFT"
    MANUAL_TRIAGE = "MANUAL_TRIAGE"  # 无 LLM 诊断时的规则型兜底


class McpTransport(StrEnum):
    STDIO = "stdio"
    SSE = "sse"
    WS = "ws"
