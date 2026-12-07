"""基于 BM25 的关键词检索索引。

对 memory_entries.content 建倒排索引，支持中文分词、增量更新与按会话过滤。
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import jieba
import unicodedata
from rank_bm25 import BM25Okapi

from app.agent.repositories.memory import MemoryRepo

logger = logging.getLogger(__name__)

STOPWORDS_FILE = Path(__file__).with_name("baidu_stopwords.txt")

SYNONYMS = {
    "人工智能": "ai",
    "AI": "ai",
    "机器学习算法": "机器学习",
    "ML": "机器学习",
}


class KeywordIndex:
    """内存态 BM25 索引，封装 jieba 分词 + BM25Okapi。"""

    def __init__(self, store: MemoryRepo):
        self._store = store
        self._ids: list[str] = []
        self._conversation_ids: list[str] = []
        self._corpus: list[list[str]] = []
        self._bm25: BM25Okapi | None = None
        self._generation = 0

    # ── 构建 / 重建 ──

    async def build(self) -> None:
        """从存储全量加载 memory_entries 并重建 BM25 索引。"""
        while True:
            generation = self._generation
            rows = await self._store.list_all_memories()
            if generation == self._generation:
                break
        self._ids.clear()
        self._conversation_ids.clear()
        self._corpus.clear()

        for row in rows:
            self._ids.append(str(row.id))
            self._conversation_ids.append(str(row.conversation_id))
            self._corpus.append(_tokenize(row.content))

        self._rebuild_bm25()
        self._generation += 1
        logger.info("BM25 index built: %d documents", len(self._ids))

    # ── 增量更新 ──

    def add(
        self,
        memory_id: str,
        content: str,
        conversation_id: str = "",
    ) -> None:
        """新增一条记忆到索引。"""
        self.upsert(memory_id, content, conversation_id)

    def upsert(self, memory_id: str, content: str, conversation_id: str = "") -> None:
        self.apply_changes([(memory_id, content, conversation_id)], [])

    def apply_changes(
        self, upserts: list[tuple[str, str, str]], removals: list[str],
    ) -> None:
        """按 ID 覆盖；一次批次只重建一次索引，重复执行不会产生重复条目。"""
        replacements = {mid: (content, cid) for mid, content, cid in upserts}
        removed = set(removals) | set(replacements)
        rows = [(mid, cid, tokens) for mid, cid, tokens in
                zip(self._ids, self._conversation_ids, self._corpus, strict=True)
                if mid not in removed]
        rows.extend((mid, cid, _tokenize(content)) for mid, (content, cid) in replacements.items())
        self._ids = [r[0] for r in rows]
        self._conversation_ids = [r[1] for r in rows]
        self._corpus = [r[2] for r in rows]
        self._rebuild_bm25()
        self._generation += 1

    def remove(self, memory_id: str) -> None:
        """从索引中移除一条记忆。"""
        self.apply_changes([], [memory_id])

    # ── 检索 ──

    def search(
        self,
        query: str,
        limit: int = 20,
        *,
        conversation_id: str | None = None,
    ) -> list[tuple[str, float]]:
        """BM25 检索，返回 [(memory_id, score), ...]，按分数降序。"""
        if self._bm25 is None or not self._corpus or limit <= 0:
            return []

        tokens = _tokenize(query)
        if not tokens:
            return []

        scores = self._bm25.get_scores(tokens)
        query_token_set = set(tokens)
        candidates = (
            (mid, float(score))
            for mid, cid, doc_tokens, score in zip(
                self._ids,
                self._conversation_ids,
                self._corpus,
                scores,
                strict=True,
            )
            if (conversation_id is None or cid == conversation_id)
            and any(token in query_token_set for token in doc_tokens)
        )

        ranked = sorted(
            candidates,
            key=lambda item: (-item[1], item[0]),
        )
        return [(mid, round(score, 4)) for mid, score in ranked[:limit]]

    # ── internal ──

    def _rebuild_bm25(self) -> None:
        if self._corpus:
            self._bm25 = BM25Okapi(self._corpus)
        else:
            self._bm25 = None


@lru_cache(maxsize=1)
def _load_stopwords() -> frozenset[str]:
    if not STOPWORDS_FILE.exists():
        return frozenset()

    return frozenset(
        line.strip()
        for line in STOPWORDS_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()

    return "".join(
        " " if unicodedata.category(char).startswith("P") else char
        for char in text
    )


def _tokenize(text: str) -> list[str]:
    stopwords = _load_stopwords()
    tokens: list[str] = []

    for word in jieba.lcut(_normalize(text)):
        word = word.strip()

        if not word or word in stopwords:
            continue

        # 同义词归一化
        word = SYNONYMS.get(word, word)

        if word and word not in stopwords:
            tokens.append(word)

    return tokens
