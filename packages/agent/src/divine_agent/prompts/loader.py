"""Prompt 加载器 + 漂移守卫（M3-5，docs/AI_AGENT.md §6）。

Prompt 以 ``(name, version)`` 寻址，并从
``prompts/{version}/{name}.md`` 读取。:func:`prompt_hash` 是
``sha256(content)``；:func:`prompt_id` 渲染出规范的可复现性 id
``"{version}/{name}@sha256:{hash}"``，持久化在 ``AgentSession.prompt_version_id`` 上。

这里刻意不导入 DB（agent 包保持存储无关）。
漂移检测的方式是把 DB 中存的哈希作为 ``stored_hash`` 传给
:func:`load`；不一致会抛 :class:`PromptDriftError`，强制
升版本而不是就地编辑。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

_PROMPTS_ROOT = Path(__file__).resolve().parent
PRD_PROMPT_VERSION = "v2"


def default_prompt_version(name: str) -> str:
    """Select the packaged workspace default without changing historical versions."""
    return PRD_PROMPT_VERSION if name == "generate-from-prd" else "v1"


class PromptDriftError(RuntimeError):
    """磁盘上的 prompt 的 SHA-256 与存储的 ``prompt_versions.hash`` 不一致。"""


class PromptNotFoundError(FileNotFoundError):
    """请求的 prompt 没有对应的 ``{version}/{name}.md`` 文件。"""


def prompt_hash(content: str) -> str:
    """返回 ``sha256(content)`` 十六进制摘要 —— prompt 的内容地址。"""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def prompt_id(name: str, version: str, content: str) -> str:
    """渲染规范 id ``"{version}/{name}@sha256:{hash}"``（§6）。"""
    return f"{version}/{name}@sha256:{prompt_hash(content)}"


def read_prompt(name: str, version: str = "v1") -> str:
    """从磁盘读取原始 prompt 文本。抛 :class:`PromptNotFoundError`。"""
    path = _PROMPTS_ROOT / version / f"{name}.md"
    if not path.is_file():
        raise PromptNotFoundError(f"No prompt {version}/{name} at {path}")
    return path.read_text(encoding="utf-8")


def list_prompts(version: str = "v1") -> list[str]:
    """返回每个 ``{version}/*.md`` 默认 prompt 的基名，已排序。

    供工作区 prompt 分叉 UI（M5-3）枚举可覆盖的 prompt。
    版本目录不存在时返回空列表。
    """
    version_dir = _PROMPTS_ROOT / version
    if not version_dir.is_dir():
        return []
    return sorted(p.stem for p in version_dir.glob("*.md"))


def load(name: str, version: str = "v1", *, stored_hash: str | None = None) -> str:
    """加载 ``{version}/{name}`` 并防漂移。

    当提供了 ``stored_hash``（来自 ``prompt_versions.hash``）且与
    磁盘上的内容哈希不同时，抛 :class:`PromptDriftError`。其消息
    会指示升版本，而不是就地编辑。
    """
    content = read_prompt(name, version)
    computed = prompt_hash(content)
    if stored_hash is not None and stored_hash != computed:
        nxt = _bump(version)
        raise PromptDriftError(
            f"Prompt {version}/{name} drifted: disk={computed[:8]}, db={stored_hash[:8]}. "
            f"Bump the version (create {nxt}) instead of editing in place."
        )
    return content


def _bump(version: str) -> str:
    """``v1`` → ``v2``；非 ``vN`` 版本加 ``-next`` 后缀。"""
    if version.startswith("v") and version[1:].isdigit():
        return f"v{int(version[1:]) + 1}"
    return f"{version}-next"
