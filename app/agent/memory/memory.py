from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from app.agent.domain.dto import MemoryDTO
from app.agent.embedding.base import EmbeddingClient
from app.agent.llm.errors import VectorStoreUnavailableError
from app.agent.memory.keyword_index import KeywordIndex
from app.agent.repositories.memory import MemoryRepo
from app.agent.store.vectorstore.base import VectorStore

logger = logging.getLogger(__name__)

_RRF_RANK_CONSTANT = 60
_RETRIEVAL_CANDIDATE_MULTIPLIER = 5
_MIN_RETRIEVAL_CANDIDATES = 20


def _rrf_contribution(rank: int) -> float:
    return 1.0 / (_RRF_RANK_CONSTANT + rank)


def _new_retrieval_item(memory_id: str) -> dict[str, Any]:
    return {
        "id": memory_id,
        "user_message": "",
        "assistant_response": "",
        "score": 0.0,
        "rrf_score": 0.0,
        "vector_score": None,
        "bm25_score": None,
        "vector_rank": None,
        "bm25_rank": None,
        "source": "",
    }


@dataclass
class MemoryService:
    vector_store: VectorStore
    memory_repo: MemoryRepo
    embedding: EmbeddingClient
    keyword_index: KeywordIndex | None = None

    async def init_service(self) -> None:
        await self.vector_store.init_store()

    async def list_recent_messages(
        self, conversation_id: str, limit: int = 12
    ) -> list[MemoryDTO]:
        return await self.memory_repo.list_recent_messages(conversation_id, limit)

    async def add_memory(
        self,
        conversation_id: str,
        user_message: str,
        assistant_response: str,
        memory_type: str,
    ) -> str:
        message = f"{user_message},{assistant_response}"
        memory_id = str(uuid.uuid4())
        metadata = {
            "user_message": user_message,
            "assistant_response": assistant_response,
        }
        await self.memory_repo.add_memory(
            conversation_id=conversation_id,
            content=message,
            memory_type=memory_type,
            metadata=metadata,
            memory_id=memory_id,
        )

        if self.keyword_index is not None:
            self.keyword_index.add(
                memory_id,
                message,
                conversation_id=conversation_id,
            )

        try:
            vector = await self.embedding.embed(message)
        except Exception:
            logger.exception(
                "Embedding generation failed; memory kept pending for retry: id=%s",
                memory_id,
            )
            return memory_id

        if not vector:
            return memory_id

        embedding_model = str(getattr(self.embedding, "model_name", "") or "")
        synced = await self.vector_store.upsert_embedding(
            memory_id=memory_id,
            conversation_id=conversation_id,
            embedding=vector,
            embedding_model=embedding_model,
        )

        if synced:
            await self.memory_repo.update_vector_sync_status(
                memory_id=memory_id,
                vector_sync_status="synced",
            )
        return memory_id

    async def delete_one_memory(self, memory_id: str) -> None:
        await self.vector_store.delete_embeddings([memory_id])
        await self.memory_repo.delete_memory(memory_id)
        if self.keyword_index is not None:
            self.keyword_index.remove(memory_id)

    async def retrieve(
        self,
        query: str,
        keyword: str | None = None,
        k: int = 4,
        *,
        conversation_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if k <= 0:
            return []

        candidate_k = max(
            k * _RETRIEVAL_CANDIDATE_MULTIPLIER,
            _MIN_RETRIEVAL_CANDIDATES,
        )
        keyword_query = keyword if keyword is not None else query
        merged: dict[str, dict[str, Any]] = {}
        vector_count = 0
        bm25_count = 0
        embedding_model = str(getattr(self.embedding, "model_name", "") or "") or None

        try:
            vector = await self.embedding.embed(query)
            if vector:
                vs_results = await self.vector_store.similarity_search(
                    vector,
                    k=candidate_k,
                    conversation_id=conversation_id,
                    embedding_model=embedding_model,
                )
                for rank, match in enumerate(vs_results, start=1):
                    memory_id = str(getattr(match, "id", ""))
                    if not memory_id:
                        logger.warning("Vector result is missing memory id")
                        continue

                    meta = getattr(match, "metadata", None) or {}
                    item = merged.setdefault(
                        memory_id,
                        _new_retrieval_item(memory_id),
                    )
                    item["user_message"] = str(
                        meta.get("user_message")
                        or meta.get("content")
                        or item["user_message"]
                    )
                    item["assistant_response"] = str(
                        meta.get("assistant_response", item["assistant_response"])
                    )
                    item["vector_score"] = float(getattr(match, "score", 0.0))
                    item["vector_rank"] = rank
                    item["rrf_score"] += _rrf_contribution(rank)
                    vector_count += 1
        except VectorStoreUnavailableError:
            logger.warning("Vector store unavailable, fallback to BM25")
        except Exception:
            logger.exception("Vector retrieval failed, fallback to BM25")

        if self.keyword_index is not None:
            try:
                keyword_results = self.keyword_index.search(
                    query=keyword_query,
                    limit=candidate_k,
                    conversation_id=conversation_id,
                )
                for rank, (memory_id, bm25_score) in enumerate(
                    keyword_results,
                    start=1,
                ):
                    row = await self.memory_repo.get_memory(memory_id)
                    if row is None:
                        logger.warning(
                            "BM25 result references missing memory: id=%s",
                            memory_id,
                        )
                        continue
                    if (
                        conversation_id is not None
                        and row.conversation_id != conversation_id
                    ):
                        continue

                    item = merged.setdefault(
                        memory_id,
                        _new_retrieval_item(memory_id),
                    )
                    row_meta = row.metadata if isinstance(row.metadata, dict) else {}
                    if not item["user_message"]:
                        item["user_message"] = str(
                            row_meta.get("user_message") or row.content or ""
                        )
                    if not item["assistant_response"] and row_meta.get("assistant_response"):
                        item["assistant_response"] = str(row_meta["assistant_response"])
                    item["bm25_score"] = float(bm25_score)
                    item["bm25_rank"] = rank
                    item["rrf_score"] += _rrf_contribution(rank)
                    bm25_count += 1
            except Exception:
                logger.exception("BM25 retrieval failed")

        for item in merged.values():
            item["score"] = item["rrf_score"]
            has_vector = item["vector_rank"] is not None
            has_bm25 = item["bm25_rank"] is not None
            if has_vector and has_bm25:
                item["source"] = "vector+bm25"
            elif has_vector:
                item["source"] = "vector"
            else:
                item["source"] = "bm25"

        ranked = sorted(
            merged.values(),
            key=lambda item: (
                -float(item["rrf_score"]),
                min(
                    rank
                    for rank in (item["vector_rank"], item["bm25_rank"])
                    if rank is not None
                ),
                str(item["id"]),
            ),
        )
        logger.info(
            "RRF retrieval completed: conversation_id=%s vector=%d bm25=%d unique=%d returned=%d",
            conversation_id,
            vector_count,
            bm25_count,
            len(merged),
            min(len(ranked), k),
        )
        return ranked[:k]


def build_memory_service(
    *,
    memory_repo: MemoryRepo,
    embedding: EmbeddingClient,
    vector_store: VectorStore,
    with_keyword_index: bool = False,
) -> MemoryService:
    keyword_index = KeywordIndex(memory_repo) if with_keyword_index else None
    return MemoryService(
        vector_store=vector_store,
        memory_repo=memory_repo,
        embedding=embedding,
        keyword_index=keyword_index,
    )
