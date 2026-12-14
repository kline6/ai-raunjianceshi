"""绑定测试：agent 模块必须在 ZERO 层级、没有 litellm/langgraph 时也能导入。

四个图模块只在函数体内（惰性）或在 TYPE_CHECKING 下（仅用于标注）
使用 langgraph，litellm_router 只在方法内使用 litellm —— 所以在缺少
'cloud' 可选依赖额外项时，这些模块的模块级导入也必须成功。
"""

from __future__ import annotations

import importlib
import sys

import pytest
from divine_agent.providers.base import ChatMessage, ModelCall, ProviderError
from divine_agent.providers.litellm_router import LiteLLMProvider


def test_agent_package_imports_without_cloud_deps() -> None:
    # 这些模块必须在没装 litellm/langgraph 的 ZERO 层级也能导入。
    for mod in (
        "divine_agent.providers.base",
        "divine_agent.providers.litellm_router",
        "divine_agent.graphs.execution",
        "divine_agent.graphs.generation",
        "divine_agent.graphs.conversation",
        "divine_agent.graphs.diagnosis",
    ):
        importlib.import_module(mod)


@pytest.mark.asyncio
async def test_completion_without_litellm_is_a_provider_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # sys.modules 里放 None 会让 `import litellm` 抛 ImportError —— 这正是
    # 跳过了 'cloud' 额外项的分包形态。它必须以 ProviderError 的形式
    # 传到调用方（表现为测试失败），绝不能变成未捕获的崩溃。
    monkeypatch.setitem(sys.modules, "litellm", None)
    provider = LiteLLMProvider(provider="custom", api_key="k", base_url="https://gw.example")
    call = ModelCall(model="mimo", messages=[ChatMessage(role="user", content="ping")])

    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(call)
    assert excinfo.value.code == "LLM_DEPS_MISSING"
