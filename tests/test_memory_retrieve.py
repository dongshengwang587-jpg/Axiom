from __future__ import annotations

import asyncio
from collections.abc import Sequence

import pytest

from app.agent.domain.dto import MemoryDTO
from app.agent.memory.memory import MemoryService
from app.agent.store.vectorstore.base import VectorMatch


class _EmbeddingStub:
    def __init__(self, *, error: Exception | None = None, model_name: str = "stub") -> None:
        self.error = error
        self.model_name = model_name
        self.calls: list[str] = []

    async def embed(self, text: str) -> list[float]:
        self.calls.append(text)
        if self.error is not None:
            raise self.error
        return [0.1, 0.2, 0.3]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [await self.embed(t) for t in texts]

    async def close(self) -> None:
        return None


class _VectorStoreStub:
    def __init__(self, results: list[VectorMatch]) -> None:
        self.results = results
        self.requested_k: int | None = None
        self.requested_conversation_id: str | None = None

    async def init_store(self) -> None:
        return None

    async def upsert_embedding(
        self,
        *,
        memory_id: str,
        conversation_id: str,
        embedding: Sequence[float],
        embedding_model: str = "",
    ) -> bool:
        return True

    async def similarity_search(
        self,
        query_embedding: Sequence[float],
        *,
        k: int,
        conversation_id: str | None = None,
        memory_type: str | None = None,
        embedding_model: str | None = None,
    ) -> list[VectorMatch]:
        self.requested_k = k
        self.requested_conversation_id = conversation_id
        return self.results[:k]

    async def delete_embeddings(self, ids: Sequence[str]) -> bool:
        return True

    async def close(self) -> None:
        return None


class _MemoryRepoStub:
    def __init__(self, rows: dict[str, MemoryDTO]) -> None:
        self.rows = rows

    async def get_memory(self, memory_id: str) -> MemoryDTO | None:
        return self.rows.get(memory_id)


class _KeywordIndexStub:
    def __init__(
        self,
        results: list[tuple[str, float]],
        *,
        error: Exception | None = None,
    ) -> None:
        self.results = results
        self.error = error
        self.calls: list[tuple[str, int, str | None]] = []

    def search(
        self,
        query: str,
        limit: int = 20,
        *,
        conversation_id: str | None = None,
    ) -> list[tuple[str, float]]:
        self.calls.append((query, limit, conversation_id))
        if self.error is not None:
            raise self.error
        return self.results[:limit]


def _row(memory_id: str, content: str, conversation_id: str = "conversation-1") -> MemoryDTO:
    return MemoryDTO(
        id=memory_id,
        conversation_id=conversation_id,
        content=content,
        memory_type="fact",
    )


def _service(
    *,
    vector_results: list[VectorMatch] | None = None,
    keyword_results: list[tuple[str, float]] | None = None,
    rows: dict[str, MemoryDTO] | None = None,
    embedding_error: Exception | None = None,
    keyword_error: Exception | None = None,
) -> tuple[MemoryService, _VectorStoreStub, _KeywordIndexStub]:
    vector_store = _VectorStoreStub(vector_results or [])
    keyword_index = _KeywordIndexStub(
        keyword_results or [],
        error=keyword_error,
    )
    service = MemoryService(
        vector_store=vector_store,  # type: ignore[arg-type]
        memory_repo=_MemoryRepoStub(rows or {}),  # type: ignore[arg-type]
        embedding=_EmbeddingStub(error=embedding_error),  # type: ignore[arg-type]
        keyword_index=keyword_index,  # type: ignore[arg-type]
    )
    return service, vector_store, keyword_index


def test_retrieve_fuses_vector_and_bm25_with_rrf() -> None:
    service, vector_store, keyword_index = _service(
        vector_results=[
            VectorMatch("a", 0.95, {"user_message": "vector a"}),
            VectorMatch("b", 0.90, {"user_message": "vector b"}),
            VectorMatch("c", 0.85, {"user_message": "vector c"}),
        ],
        keyword_results=[("b", 100.0), ("d", 1.0), ("a", 0.5)],
        rows={
            "a": _row("a", "memory a"),
            "b": _row("b", "memory b"),
            "d": _row("d", "memory d"),
        },
    )

    results = asyncio.run(
        service.retrieve(
            "semantic query",
            keyword="exact",
            k=4,
            conversation_id="conversation-1",
        )
    )

    assert [item["id"] for item in results] == ["b", "a", "d", "c"]
    assert results[0]["source"] == "vector+bm25"
    assert results[0]["vector_score"] == 0.90
    assert results[0]["bm25_score"] == 100.0
    assert results[0]["vector_rank"] == 2
    assert results[0]["bm25_rank"] == 1
    assert results[0]["rrf_score"] == pytest.approx(1 / 62 + 1 / 61)
    assert results[0]["score"] == results[0]["rrf_score"]
    assert vector_store.requested_k == 20
    assert vector_store.requested_conversation_id == "conversation-1"
    assert keyword_index.calls == [("exact", 20, "conversation-1")]


def test_retrieve_uses_query_text_when_keyword_is_missing() -> None:
    service, _, keyword_index = _service()

    assert asyncio.run(service.retrieve("fallback query", k=4)) == []

    assert keyword_index.calls == [("fallback query", 20, None)]


def test_retrieve_returns_bm25_results_when_vector_fails() -> None:
    service, _, _ = _service(
        keyword_results=[("a", 2.0)],
        rows={"a": _row("a", "memory a")},
        embedding_error=RuntimeError("embedding unavailable"),
    )

    results = asyncio.run(service.retrieve("query", k=4, conversation_id="conversation-1"))

    assert [item["id"] for item in results] == ["a"]
    assert results[0]["source"] == "bm25"


def test_retrieve_returns_vector_results_when_bm25_fails() -> None:
    service, _, _ = _service(
        vector_results=[
            VectorMatch("a", 0.9, {"user_message": "vector a"}),
        ],
        keyword_error=RuntimeError("BM25 unavailable"),
    )

    results = asyncio.run(service.retrieve("query", k=4))

    assert [item["id"] for item in results] == ["a"]
    assert results[0]["source"] == "vector"


def test_retrieve_with_non_positive_k_skips_retrieval() -> None:
    service, vector_store, keyword_index = _service()

    assert asyncio.run(service.retrieve("query", k=0)) == []

    assert vector_store.requested_k is None
    assert keyword_index.calls == []
