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

    async def list_memories_by_status(
        self, status: str, memory_type: str | None = None
    ) -> list[MemoryDTO]:
        return [
            row
            for row in self.rows.values()
            if row.extra.get("status", "active") == status
            and (memory_type is None or row.memory_type == memory_type)
        ]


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
            "c": _row("c", "memory c"),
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
        rows={"a": _row("a", "vector a")},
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


def test_retrieve_filters_low_score_vector_only_noise_but_keeps_bm25_hits() -> None:
    service, _, _ = _service(
        vector_results=[
            VectorMatch("high", 0.72),
            VectorMatch("low_vec_only", 0.20),
            VectorMatch("low_vec_with_bm25", 0.18),
        ],
        keyword_results=[("low_vec_with_bm25", 4.5)],
        rows={
            "high": _row("high", "relevant memory"),
            "low_vec_only": _row("low_vec_only", "irrelevant noise"),
            "low_vec_with_bm25": _row("low_vec_with_bm25", "exact keyword match"),
        },
    )

    results = asyncio.run(
        service.retrieve(
            "query",
            k=4,
            conversation_id="conversation-1",
            min_vector_score=0.35,
        )
    )

    ids = [item["id"] for item in results]
    assert "high" in ids
    assert "low_vec_with_bm25" in ids
    assert "low_vec_only" not in ids


def test_retrieve_applies_diversity_cap_and_backfills_remaining_slots() -> None:
    def typed_row(memory_id: str, memory_type: str) -> MemoryDTO:
        return MemoryDTO(
            id=memory_id,
            conversation_id="conversation-1",
            content=f"content {memory_id}",
            memory_type=memory_type,
        )

    service, _, _ = _service(
        vector_results=[
            VectorMatch("e1", 0.95),
            VectorMatch("e2", 0.94),
            VectorMatch("e3", 0.93),
            VectorMatch("e4", 0.92),
            VectorMatch("p1", 0.80),
        ],
        rows={
            "e1": typed_row("e1", "experiment_fact"),
            "e2": typed_row("e2", "experiment_fact"),
            "e3": typed_row("e3", "experiment_fact"),
            "e4": typed_row("e4", "experiment_fact"),
            "p1": typed_row("p1", "problem_resolution"),
        },
    )

    # 第一轮单类上限 2：选出 e1, e2, p1；第二轮补齐至 k=4：补回 e3
    results = asyncio.run(
        service.retrieve(
            "query",
            k=4,
            conversation_id="conversation-1",
            max_per_category=2,
        )
    )

    assert [item["id"] for item in results] == ["e1", "e2", "p1", "e3"]


def test_list_pinned_memories_isolates_conversation_and_respects_limits() -> None:
    rows = {
        "c1": MemoryDTO(
            id="c1",
            conversation_id="conv-1",
            content="旧约束",
            memory_type="plan_constraint",
            updated_at="2026-12-01T10:00:00+00:00",
        ),
        "c2": MemoryDTO(
            id="c2",
            conversation_id="conv-1",
            content="新约束 1",
            memory_type="plan_constraint",
            updated_at="2026-12-03T10:00:00+00:00",
        ),
        "c3": MemoryDTO(
            id="c3",
            conversation_id="conv-1",
            content="新约束 2",
            memory_type="plan_constraint",
            updated_at="2026-12-02T10:00:00+00:00",
        ),
        "other": MemoryDTO(
            id="other",
            conversation_id="conv-2",
            content="别的会话约束",
            memory_type="plan_constraint",
            updated_at="2026-12-05T10:00:00+00:00",
        ),
        "p1": MemoryDTO(
            id="p1",
            conversation_id="conv-1",
            content="研究小样本图像分类",
            memory_type="research_profile",
            updated_at="2026-12-02T10:00:00+00:00",
        ),
    }
    service, _, _ = _service(rows=rows)

    pinned = asyncio.run(service.list_pinned_memories(conversation_id="conv-1"))

    assert [item["id"] for item in pinned] == ["c2", "c3", "p1"]
    assert all(item["source"] == "pinned" for item in pinned)


def test_context_builder_expands_deictic_query_and_groups_memories() -> None:
    import json
    from unittest.mock import AsyncMock, MagicMock
    from app.agent.context.context import (
        MainTaskContextBuilder,
        MainTaskContextRequest,
        _build_retrieval_query,
    )

    recent = [
        {"role": "user", "content": "上次在 miniImageNet 上加了注意力模块"},
        {"role": "assistant", "content": "好的，记录了实验配置。"},
    ]
    vec_q, kw_q = _build_retrieval_query("那下一步怎么办？", recent)
    assert "miniImageNet" in vec_q
    assert "那下一步怎么办？" in vec_q
    assert "miniImageNet" in kw_q

    long_q = "请对比 ResNet12 与 Conv4 在 5-way 1-shot 任务上的准确率差异"
    assert _build_retrieval_query(long_q, recent) == (long_q, long_q)

    memory_service = MagicMock()
    memory_service.list_recent_messages = AsyncMock(
        return_value=[
            MemoryDTO(id="m1", conversation_id="conv-1", content="上次在 miniImageNet 上加了注意力模块", memory_type="user"),
        ]
    )
    memory_service.retrieve = AsyncMock(
        return_value=[
            {
                "id": "mem-1",
                "user_message": "学习率 0.001 下准确率下降 1.2%",
                "memory_type": "experiment_fact",
                "score": 0.03,
                "source": "vector+bm25",
            },
            {
                "id": "pin-1",
                "user_message": "显存上限 16GB",
                "memory_type": "plan_constraint",
                "score": 0.02,
                "source": "vector",
            },
        ]
    )
    memory_service.list_pinned_memories = AsyncMock(
        return_value=[
            {
                "id": "pin-1",
                "user_message": "显存上限 16GB",
                "memory_type": "plan_constraint",
                "score": 1.0,
                "source": "pinned",
            },
        ]
    )
    provider = MagicMock()
    provider.build_initial_messages.side_effect = lambda prompt, content: [
        {"role": "system", "content": prompt},
        {"role": "user", "content": content},
    ]

    builder = MainTaskContextBuilder(memory_service, provider)
    messages = asyncio.run(
        builder.build_context(
            "system prompt",
            request=MainTaskContextRequest(question="那下一步怎么办？", conversation_id="conv-1"),
        )
    )
    payload = json.loads(messages[1]["content"])
    assert payload["最近对话"] == [{"role": "user", "content": "上次在 miniImageNet 上加了注意力模块"}]
    # pin-1 去重后只保留一次且保持在 plan_constraint 分组
    assert len(payload["与问题相关的记忆"]["plan_constraint"]) == 1
    assert payload["与问题相关的记忆"]["plan_constraint"][0]["source"] == "pinned"
    assert len(payload["与问题相关的记忆"]["experiment_fact"]) == 1
