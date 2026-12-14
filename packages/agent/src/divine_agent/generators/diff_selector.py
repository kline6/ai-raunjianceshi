"""Git diff 解析器与 LLM 驱动的影响面分析器（M6-1）。

对外有两个入口：

1. :func:`parse_diff` —— 纯 Python、与 ZERO 层级兼容、不用 LLM。
   把 unified diff 字符串转换为 :class:`ChangedFile` 对象列表。

2. :func:`select_relevant_cases` —— 需要已校验的服务商（由调用方做门禁）。
   给定改动文件 + 可用测试用例摘要，向 LLM 询问哪些
   用例值得为这个 PR 运行，并返回 :class:`DiffSelectionResult`。

设计说明：
  - ``parse_diff`` 无副作用、不持有状态。没有 LLM 时
    也可安全调用；服务层在进入就绪状态分支之前就会调它。
  - ``select_relevant_cases`` 刻意接收 :class:`LLMProvider`
    （Protocol），使测试套件可以注入 :class:`MockProvider`，无需任何
    网络或环境变量。
  - 两个返回类型都是纯 Pydantic 模型，调用方可直接序列化
    进 API 响应，无需额外映射。
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel, Field

from divine_agent.providers.base import ChatMessage, ModelCall

if TYPE_CHECKING:
    from divine_agent.providers.base import LLMProvider

# ---------------------------------------------------------------------------
# 解析 unified diff 用的正则辅助
# ---------------------------------------------------------------------------

_HUNK_HEADER_RE: Final = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_FUNC_DEF_RE: Final = re.compile(
    r"^[+-][ \t]*"
    r"(?:"
    # Python：def foo(...) / async def foo(...)
    r"(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\("
    r"|"
    # JS/TS：function foo(...) / async function foo(...)
    r"(?:async\s+)?function\s+([A-Za-z_$]\w*)\s*\("
    r"|"
    # 箭头函数 / 类方法：foo(...) { 或 foo = (...) =>
    r"([A-Za-z_$]\w*)\s*(?:\([^)]*\)\s*\{|\s*=\s*(?:async\s+)?\([^)]*\)\s*=>)"
    r")",
)

# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


class ChangedFile(BaseModel):
    """从 unified diff 中提取的单个文件改动摘要。"""

    path: str
    changed_lines: list[int] = Field(default_factory=list)
    added_functions: list[str] = Field(default_factory=list)
    removed_functions: list[str] = Field(default_factory=list)


class CaseSummary(BaseModel):
    """发给 LLM 做相关性打分的轻量测试用例表示。"""

    id: str
    public_id: str
    name: str
    step_summary: str  # 所有步骤 action 拼接后的前 200 个字符


class DiffSelectionResult(BaseModel):
    """一次 diff 选择运行的结果。"""

    selected_case_ids: list[str]
    rationale: str
    all_case_ids: list[str]  # 无 LLM 回退时使用的全集
    selection_mode: str  # "llm" | "fallback_full"


# ---------------------------------------------------------------------------
# diff 解析器（纯函数，兼容 ZERO 层级）
# ---------------------------------------------------------------------------


def parse_diff(diff_text: str) -> list[ChangedFile]:
    """把 unified diff 字符串解析为 :class:`ChangedFile` 对象列表。

    支持多文件 diff。若 ``diff_text`` 为空或不包含
    可识别的 ``+++`` 头，则返回空列表（而非报错）。

    文件名只取自 ``+++`` 行（新/更新后的文件路径）；
    ``---`` 行（原始路径）被刻意忽略。

    变更行号对应 *新* 文件中的位置（来自
    ``+N,M`` hunk 头），使调用方可以与测试步骤的
    行标注做交叉引用。
    """
    if not diff_text or not diff_text.strip():
        return []

    files: list[ChangedFile] = []
    current: ChangedFile | None = None
    new_line_cursor: int = 0

    for line in diff_text.splitlines():
        # ---- 文件头 --------------------------------------------------------
        if line.startswith("+++ "):
            raw_path = line[4:]
            # 去掉 `diff -u` 可能追加的尾部时间戳。
            raw_path = re.sub(r"\s+\d{4}-\d{2}-\d{2}.*$", "", raw_path)
            # 去掉 git 添加的 b/ 前缀。
            if raw_path.startswith("b/"):
                raw_path = raw_path[2:]
            path = raw_path.strip()
            if path == "/dev/null":
                path = ""
            current = ChangedFile(path=path)
            files.append(current)
            new_line_cursor = 0
            continue

        if line.startswith("--- "):
            # --- 行出现在 +++ 之前；我们等 +++ 到了才创建 ChangedFile。
            continue

        if current is None:
            continue

        # ---- hunk 头 -------------------------------------------------------
        hunk_m = _HUNK_HEADER_RE.match(line)
        if hunk_m:
            new_line_cursor = int(hunk_m.group(1))
            continue

        # ---- 内容行 --------------------------------------------------------
        if line.startswith("+") and not line.startswith("+++"):
            current.changed_lines.append(new_line_cursor)
            new_line_cursor += 1
            func_m = _FUNC_DEF_RE.match(line)
            if func_m:
                fn_name = func_m.group(1) or func_m.group(2) or func_m.group(3) or ""
                if fn_name and fn_name not in current.added_functions:
                    current.added_functions.append(fn_name)

        elif line.startswith("-") and not line.startswith("---"):
            # 删除行不会推进新文件的游标。
            func_m = _FUNC_DEF_RE.match(line)
            if func_m:
                fn_name = func_m.group(1) or func_m.group(2) or func_m.group(3) or ""
                if fn_name and fn_name not in current.removed_functions:
                    current.removed_functions.append(fn_name)

        elif not line.startswith("\\"):
            # 上下文行（空格开头或空行）—— 会推进新文件游标。
            new_line_cursor += 1

    return [f for f in files if f.path]


# ---------------------------------------------------------------------------
# LLM 选择器（调用方必须强制就绪门禁）
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT: Final = """\
You are a test-selection assistant for a software quality platform called Divine.
Your task: given a list of changed source files (with their modified functions) and
a list of test cases (each with a short step summary), identify which test cases are
most likely to catch regressions introduced by these changes.

Respond with ONLY a valid JSON object — no markdown fences, no prose outside the object:
{
  "selected_ids": ["<case_id>", ...],
  "rationale": "<one sentence explaining the selection>"
}

Be conservative: prefer over-selecting to under-selecting.
If no test cases are clearly relevant, return all provided case ids.
"""

_MAX_CHANGED_FILES_IN_PROMPT: Final = 30
_MAX_CASES_IN_PROMPT: Final = 200


def _build_user_message(
    changed_files: list[ChangedFile],
    available_cases: list[CaseSummary],
) -> str:
    """格式化发给 LLM 的 user 轮内容，用于基于 diff 的用例选择。"""
    files_part: list[dict[str, object]] = []
    for cf in changed_files[:_MAX_CHANGED_FILES_IN_PROMPT]:
        entry: dict[str, object] = {"path": cf.path}
        if cf.added_functions:
            entry["added_functions"] = cf.added_functions
        if cf.removed_functions:
            entry["removed_functions"] = cf.removed_functions
        if cf.changed_lines:
            entry["changed_line_count"] = len(cf.changed_lines)
        files_part.append(entry)

    cases_part = [
        {
            "id": c.id,
            "public_id": c.public_id,
            "name": c.name,
            "step_summary": c.step_summary[:200],
        }
        for c in available_cases[:_MAX_CASES_IN_PROMPT]
    ]

    return json.dumps(
        {"changed_files": files_part, "test_cases": cases_part},
        ensure_ascii=False,
        indent=2,
    )


async def select_relevant_cases(
    changed_files: list[ChangedFile],
    available_cases: list[CaseSummary],
    provider: LLMProvider,
    *,
    model: str = "mock-1",
) -> DiffSelectionResult:
    """向 LLM 询问哪些测试用例与给定 diff 相关。

    调用方必须先自行强制 LLM 就绪门禁。

    当 LLM 返回无法解析的 JSON 或空选择时，本函数会
    回退为全部用例 id，以免意外丢失覆盖率。

    ``model`` 是从生效的
    :class:`~divine_db.models.llm_config.LLMConfig` 解析出的 LiteLLM 模型 id。
    """
    all_ids = [c.id for c in available_cases]

    if not available_cases:
        return DiffSelectionResult(
            selected_case_ids=[],
            rationale="No test cases available in the suite.",
            all_case_ids=[],
            selection_mode="llm",
        )

    if not changed_files:
        return DiffSelectionResult(
            selected_case_ids=all_ids,
            rationale="Empty diff — returning full suite as a precaution.",
            all_case_ids=all_ids,
            selection_mode="llm",
        )

    user_msg = _build_user_message(changed_files, available_cases)
    call = ModelCall(
        model=model,
        messages=[
            ChatMessage(role="system", content=_SYSTEM_PROMPT),
            ChatMessage(role="user", content=user_msg),
        ],
        temperature=0.0,
        max_tokens=1024,
        cache_control=False,
    )

    try:
        result = await provider.complete(call)
        raw = result.content.strip()
        # 去掉意外混入的 markdown 代码围栏。
        if raw.startswith("```"):
            raw = re.sub(r"^```[a-z]*\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)
        parsed: dict[str, object] = json.loads(raw)
        raw_ids = parsed.get("selected_ids")
        selected_ids: list[str] = [str(i) for i in raw_ids] if isinstance(raw_ids, list) else []
        rationale: str = str(parsed.get("rationale") or "LLM selection")

        # 守卫：只保留 available_cases 中真实存在的 id。
        valid_set = set(all_ids)
        selected_ids = [i for i in selected_ids if i in valid_set]

        if not selected_ids:
            selected_ids = all_ids
            rationale = (
                f"LLM returned empty selection — defaulting to full suite. "
                f"Original rationale: {rationale}"
            )

    except Exception:
        selected_ids = all_ids
        rationale = "LLM selection failed — returning full suite as a precaution."

    return DiffSelectionResult(
        selected_case_ids=selected_ids,
        rationale=rationale,
        all_case_ids=all_ids,
        selection_mode="llm",
    )
