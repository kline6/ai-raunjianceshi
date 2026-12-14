"""各代理图共用的辅助函数（M3-4）。"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from divine_agent.providers.base import ChatMessage, ModelCall

if TYPE_CHECKING:
    from divine_agent.providers.base import CompletionResult, LLMProvider


def parse_json_object(text: str) -> dict[str, object]:
    """解析 ``text`` 中的第一个 JSON 对象。失败时返回 ``{}``。

    LLM 有时会把 JSON 包在散文或 ```` ```json ```` 代码围栏里；这里在解析前
    从第一个 ``{`` 切到最后一个 ``}``，使各图在没有
    每个服务商都保证严格输出的情况下依然稳健。
    """
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return {}
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def complete_with_prompt(
    provider: LLMProvider,
    *,
    model: str,
    system: str,
    user: str,
    seed: int | None = None,
    temperature: float = 0.2,
    max_tokens: int = 4096,
) -> CompletionResult:
    """通过 ``provider`` 跑一次 system+user 的单次补全。"""
    call = ModelCall(
        model=model,
        messages=[
            ChatMessage(role="system", content=system),
            ChatMessage(role="user", content=user),
        ],
        seed=seed,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return await provider.complete(call)


# 用例生成的输出上限。推理型模型（例如挂在
# OpenAI 兼容网关后面的 deepseek-v4-pro）会把推理写进 ``content``，有时
# 会跑过旧的 4096 默认值，把 JSON 截断。8192 是 Divine 目标
# 当前托管模型里最小的输出上限。
GENERATION_MAX_TOKENS = 8192
TRUNCATED = "LLM_OUTPUT_TRUNCATED"


def truncated_without_cases(result: CompletionResult) -> bool:
    """模型在产出可用用例列表之前就撞到 token 上限时为真。

    调用方据此上报 :data:`TRUNCATED`，而不是悄悄返回零个草稿。
    """
    if result.finish_reason != "length":
        return False
    cases = parse_json_object(result.content).get("cases")
    return not (isinstance(cases, list) and cases)
