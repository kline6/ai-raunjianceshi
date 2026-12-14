"""用于步骤执行与 DDT 执行的通用变量解析器。

解析优先级：
1. 用例数据集行值（当前迭代行：例如 row["values"][key]）
2. 测试集变量（针对特定测试集覆盖工作区变量）
3. 工作区变量（工作区级默认值）
4. 环境变量（os.environ 回退）

支持的语法：
- {{variable_name}}
- ${variable_name}（可选的兼容写法）
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from divine_shared.variable_bindings import VARIABLE_PATTERN, dataset_value

if TYPE_CHECKING:
    import re


class VariableResolver:
    """跨数据集、测试集、工作区与环境解析模板变量。"""

    def __init__(
        self,
        *,
        dataset_row: dict[str, Any] | None = None,
        suite_variables: dict[str, str] | None = None,
        workspace_variables: dict[str, str] | None = None,
        env_fallback: bool = True,
    ) -> None:
        self.dataset_row = dataset_row or {}
        self.suite_variables = suite_variables or {}
        self.workspace_variables = workspace_variables or {}
        self.env_fallback = env_fallback

    def get(self, key: str) -> str | None:
        """按 key 沿层级解析变量。"""
        # 1. 数据集行
        if isinstance(self.dataset_row, dict):
            resolved = dataset_value(self.dataset_row, key)
            if resolved is not None:
                return resolved

        # 2. 测试集变量
        if key in self.suite_variables:
            val = self.suite_variables[key]
            return str(val) if val is not None else ""

        # 3. 工作区变量
        if key in self.workspace_variables:
            val = self.workspace_variables[key]
            return str(val) if val is not None else ""

        # 4. 环境变量回退
        if self.env_fallback and key in os.environ:
            return os.environ[key]

        return None

    def interpolate_string(self, text: str) -> str:
        """把 {{key}} 或 ${key} 替换为解析后的值。

        未能解析的占位符保持原样。
        """
        if not text or not isinstance(text, str):
            return text

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1) or match.group(2)
            resolved = self.get(key)
            if resolved is not None:
                return resolved
            return match.group(0)

        return VARIABLE_PATTERN.sub(_replace, text)

    def interpolate_data(self, data: Any) -> Any:
        """递归地对 dict、list 与字符串做插值。"""
        if isinstance(data, str):
            return self.interpolate_string(data)
        if isinstance(data, dict):
            return {k: self.interpolate_data(v) for k, v in data.items()}
        if isinstance(data, list):
            return [self.interpolate_data(item) for item in data]
        return data
