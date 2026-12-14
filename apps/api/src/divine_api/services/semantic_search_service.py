"""SemanticSearchService——按嵌入向量排序的测试用例搜索（M4-2）。

用配置好的本地 :class:`~divine_core.embeddings.Embedder` 嵌入查询与候选
用例文本（``ZERO + fastembed`` 下用 fastembed，测试中用确定性
模拟实现），再按余弦相似度排序。没有配置嵌入器时
（未设置 ``DIVINE_EMBEDDINGS``）退化为词法子串
打分，使搜索在没有 LLM 时仍能返回结果——只是没有语义召回。

按需嵌入（而不是持久化 pgvector 列）让 M4-2 免于
一次 schema 迁移 + 回填；为大型测试集持久化向量是 v1.x 的
优化，另行跟踪。
"""

from __future__ import annotations

from dataclasses import dataclass

from divine_core.embeddings import Embedder, cosine_similarity


@dataclass(frozen=True)
class SearchHit:
    """一个已排序候选：用例 id、展示名，以及 0..1 的相关度分数。"""

    case_id: str
    name: str
    score: float


@dataclass(frozen=True)
class Candidate:
    """一个被投影为可嵌入文本的可搜索测试用例。"""

    case_id: str
    name: str
    text: str


class SemanticSearchService:
    """把测试用例候选按查询排序，语义或词法。"""

    def __init__(self, embedder: Embedder | None) -> None:
        self._embedder = embedder

    @property
    def mode(self) -> str:
        return "semantic" if self._embedder is not None else "lexical"

    def rank(self, query: str, candidates: list[Candidate], *, top_k: int = 10) -> list[SearchHit]:
        """返回至多 ``top_k`` 条命中，按相关度降序。"""
        query = query.strip()
        if not query or not candidates:
            return []
        scored = (
            self._rank_semantic(query, candidates)
            if self._embedder is not None
            else self._rank_lexical(query, candidates)
        )
        scored.sort(key=lambda h: h.score, reverse=True)
        return [h for h in scored if h.score > 0.0][:top_k]

    def _rank_semantic(self, query: str, candidates: list[Candidate]) -> list[SearchHit]:
        embedder = self._embedder
        assert embedder is not None
        vectors = embedder.embed([query, *[c.text for c in candidates]])
        query_vec = vectors[0]
        return [
            SearchHit(c.case_id, c.name, cosine_similarity(query_vec, vec))
            for c, vec in zip(candidates, vectors[1:], strict=True)
        ]

    def _rank_lexical(self, query: str, candidates: list[Candidate]) -> list[SearchHit]:
        terms = {t for t in query.lower().split() if t}
        hits: list[SearchHit] = []
        for c in candidates:
            haystack = c.text.lower()
            matched = sum(1 for t in terms if t in haystack)
            score = matched / len(terms) if terms else 0.0
            hits.append(SearchHit(c.case_id, c.name, score))
        return hits
