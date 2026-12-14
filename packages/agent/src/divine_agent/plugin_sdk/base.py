"""AgentPluginBase —— M8 自定义代理插件的抽象基类与 YAML 规格。

每个自定义代理都必须：
  1. 定义类级 ``spec: AgentPluginSpec``，描述身份/配置。
  2. 实现 ``build_context``，向 LLM 系统 prompt 注入额外上下文。

插件类在启动时通过 ``divine.plugins`` Python entry point
组被发现（见 :mod:`divine_agent.plugin_sdk.loader`），并注册进
:data:`divine_agent.plugin_sdk.registry.PLUGIN_REGISTRY`。
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod

from pydantic import BaseModel, ConfigDict, Field, field_validator

_SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class AgentPluginSpec(BaseModel):
    """自定义代理插件的 YAML 可序列化描述符（M8-1）。

    ``name`` 必须是合法 slug（kebab-case，不含空格），且在
    工作区内唯一。代理插件要求工作区 LLM 已就绪。
    """

    model_config = ConfigDict(frozen=True)

    name: str = Field(
        description="Unique slug (kebab-case). Used as the lookup key in the registry.",
    )
    version: str = Field(
        description="SemVer string, e.g. '1.0.0'.",
    )
    display_name: str = Field(
        description="Human-readable label shown in the UI.",
    )
    description: str = Field(
        description="Short explanation of what this agent does.",
    )
    system_prompt: str = Field(
        max_length=4000,
        description="System prompt injected ahead of the user turn. Max 4000 chars.",
    )
    tool_whitelist: list[str] = Field(
        default_factory=list,
        description=(
            "MCP tool names this agent may call (e.g. 'playwright_mcp.navigate'). "
            "Empty list means all tools are permitted."
        ),
    )
    model_preference: str | None = Field(
        default=None,
        description=(
            "LiteLLM model string (e.g. 'claude-sonnet-4-6'). "
            "None falls back to the workspace default."
        ),
    )
    target_kind_filter: list[str] = Field(
        default_factory=list,
        description=(
            "TargetKind values this agent handles (e.g. ['BE_REST', 'FE_WEB']). "
            "Empty list means the agent handles all target kinds."
        ),
    )
    author: str | None = Field(default=None, description="Plugin author name or email.")
    homepage: str | None = Field(default=None, description="URL to plugin docs / repo.")

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        if not _SLUG_RE.match(v):
            raise ValueError(
                f"name must be kebab-case (lowercase letters, digits, hyphens), got {v!r}"
            )
        return v


class AgentPluginBase(ABC):
    """每个自定义代理插件都必须继承的抽象基类。

    子类必须设置类级 ``spec: AgentPluginSpec``。加载器
    在发现时校验这一点，并跳过不符合的类。

    Example::

        class MyAgent(AgentPluginBase):
            spec = AgentPluginSpec(
                name="my-agent",
                version="1.0.0",
                display_name="My Agent",
                description="Does something useful.",
                system_prompt="You are a helpful agent...",
            )

            async def build_context(self, test_case_id: str, step_index: int) -> dict[str, object]:
                return {"extra_hint": "look for XSS patterns"}
    """

    spec: AgentPluginSpec  # 类级属性；具体子类必须设置它

    @abstractmethod
    async def build_context(self, test_case_id: str, step_index: int) -> dict[str, object]:
        """返回注入 LLM 系统 prompt 的额外上下文。

        返回的 dict 会被序列化为 JSON，并在用户回合之前
        作为 ``<context>`` 块追加到系统 prompt 之后。

        参数:
            test_case_id: 正在执行的测试用例 ID。
            step_index: 该步骤在测试用例内的零基索引。

        返回:
            一个可 JSON 序列化的上下文条目 dict。
        """
