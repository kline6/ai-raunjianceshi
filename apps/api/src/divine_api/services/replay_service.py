"""时间旅行回放的状态增量计算（M5-1）。

纯函数、确定性、不用 LLM：给定执行器捕获的按步骤 ``state_snapshot`` 字典
（已规范化的 MCP 输出），计算相邻步骤之间的键级增量，
使回放界面能渲染差异查看器（「这一步改了什么」）。
无 LLM、无数据库——路由载入步骤并把它们的快照喂给
:func:`compute_state_delta`。

快照被摊平成点分路径（``a.b.c``），使嵌套对象以
稳定的粒度做差异；列表值按其 JSON 编码比较（一次列表编辑
表现为单个变更路径，而不是嘈杂的位置抖动）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

# 一个增量操作：某个键在两步之间被新增、删除，或值发生变化。
DeltaOp = str  # "added" | "removed" | "changed"


@dataclass(frozen=True)
class StateChange:
    """前一步与当前步骤快照之间的一处键级变更。"""

    path: str
    op: DeltaOp
    before: str | None
    after: str | None


def _flatten(value: Any, prefix: str = "") -> dict[str, str]:
    """把快照摊平为 ``{dotted_path: json_scalar}``。

        嵌套 dict 递归；其他一切（标量、列表）在其
        路径上 JSON 编码，使两份快照按稳定的字符串值比较。
    """
    out: dict[str, str] = {}
    if isinstance(value, dict):
        if not value:
            out[prefix or "."] = "{}"
            return out
        for key, child in value.items():
            child_prefix = f"{prefix}.{key}" if prefix else str(key)
            out.update(_flatten(child, child_prefix))
        return out
    out[prefix or "."] = json.dumps(value, sort_keys=True, default=str)
    return out


def compute_state_delta(
    previous: dict[str, Any] | None, current: dict[str, Any] | None
) -> list[StateChange]:
    """返回从 ``previous`` 到 ``current`` 的排序后键级增量。

        ``None`` 快照视为空。结果是确定性的（按路径排序），
        使同一次执行始终渲染出完全相同的差异。
    """
    prev_flat = _flatten(previous) if previous else {}
    cur_flat = _flatten(current) if current else {}
    changes: list[StateChange] = []
    for path in sorted(set(prev_flat) | set(cur_flat)):
        before = prev_flat.get(path)
        after = cur_flat.get(path)
        if before == after:
            continue
        if before is None:
            changes.append(StateChange(path=path, op="added", before=None, after=after))
        elif after is None:
            changes.append(StateChange(path=path, op="removed", before=before, after=None))
        else:
            changes.append(StateChange(path=path, op="changed", before=before, after=after))
    return changes
