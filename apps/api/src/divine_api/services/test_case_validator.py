"""按步骤的 MCP 服务商校验器，供测试用例写入共用。

每一步的 ``mcp_provider`` 必须是
  内置的 bundled 服务商（``api-http-mcp``、``playwright-mcp``、
  ``postgres-mcp``、``jirac-mcp``、``github-mcp-server``），或存在于
  工作区的 ``mcp_providers`` 表中。未知服务商抛 404。

两条规则都以类型化异常暴露，使路由（以及任何内部调用方
——临时执行、autopilot）可以把它们统一转成规范的 API 错误
信封。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from divine_mcp.providers.builtin_specs import BUILTIN_SPECS


class _StepLike(Protocol):
    """校验器所需的结构化类型——Pydantic DTO 与 SQLAlchemy
        :class:`TestStep` ORM 行都满足这个形状，因此 M1d-8 临时执行
        的预检可以对已持久化的行重跑校验而无需
        额外一次 DTO 转换。
    """

    @property
    def mcp_provider(self) -> str: ...


# 即使工作区在 ``mcp_providers`` 中没有行，步骤仍可指名的
# MCP 服务商：全部内置项（注册表按工作区种入这些）
# 加上随规格清单之外发布的集成服务器。
#
# 派生而来，不是手工列举。它曾是一份在 ``run_service`` 里重复的
# 字面 frozenset，还附注释要求两份保持同步——等到
# 桌面端服务商落地时，两处早已漂移（这里 5 个
# 名字，那里 3 个），于是一个指名真实内置项的步骤被判为
# 未注册而拒绝。``run_service`` 现在 import 这里；只有一个清单。
_EXTRA_MCP_PROVIDERS: frozenset[str] = frozenset({"jirac-mcp", "github-mcp-server"})

BUNDLED_MCP_PROVIDERS: frozenset[str] = frozenset(
    {spec.name for spec in BUILTIN_SPECS} | _EXTRA_MCP_PROVIDERS
)


class StepValidationError(Exception):
    """校验器错误的基类，便于调用方只用一种类型 ``except``。"""


class McpProviderNotRegisteredError(StepValidationError):
    """步骤引用的 MCP 服务商既非内置，也不在 ``mcp_providers`` 中。"""

    def __init__(self, name: str, step_index: int) -> None:
        super().__init__(f"MCP provider {name!r} is not registered for this workspace")
        self.name = name
        self.step_index = step_index


def validate_steps(
    steps: Sequence[_StepLike],
    *,
    registered_mcp_names: set[str],
) -> None:
    """按顺序校验每一步；遇首个失败即抛出。

        首个失败已足够——前端「遇错即拒」的界面每个提交周期只显示
        一个行内标记。一次性暴露所有错误需要一种更丰富的错误信封
        形状，而 ``docs/API.md`` 未规定；保持与执行器创建执行时的
        校验器行为一致（每次提交一个错误）。
    """
    allowed = set(registered_mcp_names) | BUNDLED_MCP_PROVIDERS
    for index, step in enumerate(steps):
        if step.mcp_provider not in allowed:
            raise McpProviderNotRegisteredError(name=step.mcp_provider, step_index=index)
