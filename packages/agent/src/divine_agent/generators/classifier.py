"""基于规则的目标分类器（M2 Task 1）。

纯函数、确定性、不用 LLM。给定一个
:class:`GenerationInput`，返回 :class:`ClassificationResult`，描述最可能的
:class:`TargetKind`、推荐的 MCP 服务商名，以及一种生成策略
（外加受 LLM 门禁约束的备选策略）。第一条命中的规则胜出。

M2 的其他生成器都会查询它来选择默认路由。

注意：规范的 :class:`TargetKind` 没有 ``MIXED`` 值，因此自由格式文本
（通常是一份 PRD）会映射为 ``CUSTOM``，策略为 ``prd-parsing``。
"""

from __future__ import annotations

import json
import re
from typing import Final
from urllib.parse import urlparse

from divine_shared.domain.enums import TargetKind
from divine_shared.schemas.generator_input import (
    ClassificationResult,
    GenerationInput,
    GenerationInputKind,
    RecommendedMcp,
    RecommendedStrategy,
    StrategyAlternative,
)

_OPENAPI_URL_RE: Final = re.compile(r"/(openapi|swagger)(\.json|\.yaml|\.yml)$", re.I)
_GRAPHQL_URL_TOKENS: Final = ("graphql", "/gql")
_K8S_KIND_RE: Final = re.compile(
    r"^kind:\s*(Deployment|Service|StatefulSet|DaemonSet|Ingress|ConfigMap|Job|CronJob)\b",
    re.M,
)


# 每条规则的结果常量：目标类型、置信度、默认 MCP 服务商、
# 策略与备选策略。以规则
# 标签为键（不是 TargetKind —— ``prd_text`` 与 ``custom`` 都映射为 CUSTOM）。
_RULE_RESULTS: Final[
    dict[
        str,
        tuple[TargetKind, float, str, RecommendedStrategy, tuple[RecommendedStrategy, ...]],
    ]
] = {
    "be_rest": (
        TargetKind.BE_REST,
        0.95,
        "api-http-mcp",
        RecommendedStrategy.OPENAPI_GENERATOR,
        (RecommendedStrategy.PRD_PARSING,),
    ),
    "be_graphql": (
        TargetKind.BE_GRAPHQL,
        0.9,
        "graphql-mcp",
        RecommendedStrategy.OPENAPI_GENERATOR,
        (),
    ),
    "be_grpc": (TargetKind.BE_GRPC, 0.9, "grpc-mcp", RecommendedStrategy.OPENAPI_GENERATOR, ()),
    "fe_web": (
        TargetKind.FE_WEB,
        0.7,
        "playwright-mcp",
        RecommendedStrategy.URL_CRAWLER,
        (RecommendedStrategy.RECORDER, RecommendedStrategy.URL_SEMANTIC),
    ),
    "fe_mobile": (TargetKind.FE_MOBILE, 0.95, "appium-mcp", RecommendedStrategy.URL_CRAWLER, ()),
    "data": (TargetKind.DATA, 0.95, "postgres-mcp", RecommendedStrategy.OPENAPI_GENERATOR, ()),
    "infra": (TargetKind.INFRA, 0.85, "kubernetes-mcp", RecommendedStrategy.OPENAPI_GENERATOR, ()),
    # 自由格式文本 —— 没有规范的 MIXED 类型，因此映射为 CUSTOM + PRD 解析。
    # PRD 解析由 LLM 驱动；录制器是可选的备选。
    "prd_text": (
        TargetKind.CUSTOM,
        0.6,
        "playwright-mcp",
        RecommendedStrategy.PRD_PARSING,
        (RecommendedStrategy.RECORDER,),
    ),
    "custom": (TargetKind.CUSTOM, 0.3, "playwright-mcp", RecommendedStrategy.RECORDER, ()),
}

# 数据库连接 URL 的 scheme —— 内置 MCP 服务商（覆盖 ``data``
# 规则的默认服务商）。
_DATA_SCHEME_PROVIDERS: Final[dict[str, str]] = {
    "postgresql": "postgres-mcp",
    "mysql": "mysql-mcp",
    "mongodb": "mongo-mcp",
}


def _result(rule: str, rationale: str, *, mcp_name: str | None = None) -> ClassificationResult:
    """为一条命中的规则构造 :class:`ClassificationResult`。"""
    target_kind, confidence, default_mcp, strategy, alt_pairs = _RULE_RESULTS[rule]
    return ClassificationResult(
        target_kind=target_kind,
        confidence=confidence,
        recommended_mcp=RecommendedMcp(name=mcp_name if mcp_name is not None else default_mcp),
        recommended_strategy=strategy,
        alternatives=[StrategyAlternative(strategy=strategy) for strategy in alt_pairs],
        rationale=rationale,
    )


def classify(inp: GenerationInput) -> ClassificationResult:
    """基于规则的分类器；第一条命中的规则胜出。"""
    # 基于 URL 的信号
    if inp.kind == GenerationInputKind.URL:
        parsed = urlparse(inp.value)
        path_lower = parsed.path.lower()
        if _OPENAPI_URL_RE.search(path_lower):
            return _result("be_rest", "URL ends in openapi|swagger spec path")
        if any(t in inp.value.lower() for t in _GRAPHQL_URL_TOKENS):
            return _result("be_graphql", "URL contains graphql token")
        if parsed.scheme in _DATA_SCHEME_PROVIDERS:
            return _result(
                "data",
                "DB connection URL scheme",
                mcp_name=_DATA_SCHEME_PROVIDERS[parsed.scheme],
            )
        if parsed.scheme in {"http", "https"}:
            return _result("fe_web", "Generic HTTP(S) URL — assume web UI")
    # 文件名信号（文件内容类别）
    if inp.kind == GenerationInputKind.FILE_CONTENT and inp.filename:
        low = inp.filename.lower()
        if low.endswith(".graphql"):
            return _result("be_graphql", "Filename ends in .graphql")
        if low.endswith(".proto"):
            return _result("be_grpc", "Filename ends in .proto")
        if low.endswith((".apk", ".ipa")):
            return _result("fe_mobile", "Mobile binary file extension")
    # 请求体内容信号（file_content 或 raw_text）
    if inp.kind in {GenerationInputKind.FILE_CONTENT, GenerationInputKind.RAW_TEXT}:
        body = inp.value
        try:
            j = json.loads(body)
            if isinstance(j, dict):
                if "openapi" in j or "swagger" in j:
                    return _result("be_rest", "JSON body has openapi/swagger field")
                if j.get("kind") == "Service" and "spec" in j:
                    return _result("infra", "JSON body kind=Service with spec")
        except ValueError:  # json.JSONDecodeError 是 ValueError 的子类
            pass
        if _K8S_KIND_RE.search(body):
            return _result("infra", "YAML kind: Deployment/Service/...")
    # Content-Type 信号
    if inp.content_type_hint:
        ct = inp.content_type_hint.lower()
        if ct.startswith("text/html"):
            return _result("fe_web", "Content-Type text/html")
        if ct.startswith(("text/markdown", "text/plain")):
            return _result("prd_text", "Free-form text — likely PRD")
    return _result("custom", "No rule matched")
