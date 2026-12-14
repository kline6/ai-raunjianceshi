"""本地文本 embeddings（M4-2）—— fastembed BAAI/bge-small，确定性 mock 兜底。

Embeddings 支撑对测试用例的语义搜索，且无需云端 LLM —— 它们跑在
``ZERO + fastembed`` 组合里（``DIVINE_EMBEDDINGS=fastembed``）。模型是
384 维的 ``BAAI/bge-small-en-v1.5``，fastembed 通过 ONNX 在 CPU 上运行它，
因此气隙 / ZERO 层级部署不花 API key 也能有语义搜索。

ZERO 安全：只有环境选择启用时才惰性导入 ``fastembed``。
``DIVINE_EMBEDDINGS`` 未设置/为 ``none`` 时没有 embedder，调用方降级为
词法搜索。测试 + 确定性评估使用 :class:`MockEmbedder`，一个
哈希播种、不需要下载模型的 embedder。

:class:`Embedder` Protocol 刻意很小（``dimension`` + ``embed``），
使未来的服务商（OpenAI embeddings、另一个本地模型）可以插入
而不动调用点。
"""

from __future__ import annotations

import hashlib
import math
import os
from itertools import pairwise
from typing import Final, Protocol, runtime_checkable

EMBED_DIM: Final[int] = 384
DEFAULT_MODEL: Final[str] = "BAAI/bge-small-en-v1.5"


@runtime_checkable
class Embedder(Protocol):
    """把文本映射为固定维度的近似单位向量。"""

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class MockEmbedder:
    """面向 ZERO 评估 + 测试的确定性、无依赖 embedder。

    把 token shingle 哈希进固定向量，使相似字符串在
    余弦下彼此靠近。不具备真正语义 —— 只保证稳定 + 便宜。真正的
    语义质量需要 :class:`FastEmbedEmbedder`。
    """

    def __init__(self, dimension: int = EMBED_DIM) -> None:
        self._dim = dimension

    @property
    def dimension(self) -> int:
        return self._dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self._dim
        tokens = text.lower().split()
        # 一元 + 二元哈希进桶 —— 让词法重叠获得
        # 一个无需任何模型的余弦信号。
        grams = tokens + [f"{a}_{b}" for a, b in pairwise(tokens)]
        for gram in grams:
            h = int.from_bytes(hashlib.blake2b(gram.encode(), digest_size=4).digest(), "big")
            vec[h % self._dim] += 1.0
        return _l2_normalize(vec)


class FastEmbedEmbedder:
    """经 fastembed（ONNX）的本地 CPU embeddings。模型下载一次后缓存。

    惰性：``fastembed`` 导入 + 模型加载都发生在首次 ``embed``，因此
    导入本模块依旧便宜且 ZERO 安全。
    """

    def __init__(self, model_name: str = DEFAULT_MODEL) -> None:
        self._model_name = model_name
        self._model: object | None = None

    @property
    def dimension(self) -> int:
        return EMBED_DIM

    def _ensure_model(self) -> object:
        if self._model is None:
            from fastembed import TextEmbedding  # 惰性 —— 重导入

            self._model = TextEmbedding(model_name=self._model_name)
        return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = self._ensure_model()
        # fastembed 产出 numpy 数组；归一为普通 float 列表，使
        # 栈的其余部分永不依赖 numpy 类型。
        embed_fn = model.embed  # type: ignore[attr-defined]
        return [list(map(float, vec)) for vec in embed_fn(texts)]


def get_embedder() -> Embedder | None:
    """从环境解析配置的 embedder，或 ``None``（词法兜底）。

    ``DIVINE_EMBEDDINGS``：``fastembed`` —— 真实本地模型；``mock`` ——
    确定性测试 embedder；未设置 / ``none`` / ``disabled`` —— ``None``。
    """
    choice = os.environ.get("DIVINE_EMBEDDINGS", "none").strip().lower()
    if choice in {"", "none", "disabled"}:
        return None
    if choice == "mock":
        return MockEmbedder()
    if choice == "fastembed":
        return FastEmbedEmbedder(os.environ.get("DIVINE_EMBEDDINGS_MODEL", DEFAULT_MODEL))
    raise ValueError(f"unknown DIVINE_EMBEDDINGS={choice!r} (expected fastembed|mock|none)")


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """两个等长向量的余弦相似度；任一为零向量则为 0.0。"""
    if len(a) != len(b):
        raise ValueError(f"dimension mismatch: {len(a)} vs {len(b)}")
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0.0:
        return vec
    return [x / norm for x in vec]
