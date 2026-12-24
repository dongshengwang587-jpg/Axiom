from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import Any

from app.agent.domain.dto import MemoryDTO
from app.agent.domain.memory_decision import MemoryApplyResult, MemoryDecisionEvent
from app.agent.embedding.base import EmbeddingClient
from app.agent.llm.errors import VectorStoreUnavailableError
from app.agent.memory.keyword_index import KeywordIndex
from app.agent.repositories.memory import MemoryRepo
from app.agent.store.vectorstore.base import VectorStore

logger = logging.getLogger(__name__)

_RRF_RANK_CONSTANT = 60
_RETRIEVAL_CANDIDATE_MULTIPLIER = 5
_MIN_RETRIEVAL_CANDIDATES = 20
_RECENCY_SENSITIVE_TYPES = frozenset({
    "experiment_fact",
    "problem_resolution",
    "research_progress",
})
_DEFAULT_PINNED_LIMITS: dict[str, int] = {
    "plan_constraint": 2,
    "research_profile": 1,
}


def _rrf_contribution(rank: int) -> float:
    return 1.0 / (_RRF_RANK_CONSTANT + rank)


def _parse_iso_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _recency_multiplier(memory_type: str | None, updated_at: Any, now: datetime) -> float:
    """对时效敏感类别施加轻量新近度加权（1.0 ~ 1.1），30 天半衰期。"""
    if memory_type not in _RECENCY_SENSITIVE_TYPES:
        return 1.0
    ts = _parse_iso_datetime(updated_at)
    if ts is None:
        return 1.0
    age_days = max(0.0, (now - ts).total_seconds() / 86400.0)
    decay = math.exp(-age_days / 30.0)
    return 1.0 + 0.1 * decay


def _apply_diversity_cap(
    ranked: list[dict[str, Any]],
    *,
    k: int,
    max_per_category: int | None,
) -> list[dict[str, Any]]:
    """两轮类别均衡截断：先按单类上限选优，不足 k 条时按分数顺序补齐。"""
    if max_per_category is None or max_per_category <= 0:
        return ranked[:k]

    selected: list[dict[str, Any]] = []
    overflow: list[dict[str, Any]] = []
    counts: dict[str, int] = {}

    for item in ranked:
        category = str(item.get("memory_type") or "other")
        if counts.get(category, 0) < max_per_category:
            selected.append(item)
            counts[category] = counts.get(category, 0) + 1
            if len(selected) >= k:
                return selected
        else:
            overflow.append(item)

    if len(selected) < k:
        selected.extend(overflow[: k - len(selected)])
    return selected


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
    on_index_work: Callable[[], None] | None = None

    async def apply_decision(self, event: MemoryDecisionEvent) -> MemoryApplyResult:
        result = await self.memory_repo.apply_decision(event)
        if result.status == "rejected":
            logger.warning("Memory decision rejected: event=%s reason=%s", event.event_id, result.reason)
        else:
            self._notify_index_work()
        return result

    def _notify_index_work(self) -> None:
        if self.on_index_work is not None:
            try:
                self.on_index_work()
            except Exception:
                # 事务已提交；通知失败由周期扫描补偿，不重新应用决策。
                logger.exception("Index notification failed; pending jobs remain durable")

    async def init_service(self) -> None:
        await self.vector_store.init_store()

    async def list_recent_messages(
        self, conversation_id: str, limit: int = 12
    ) -> list[MemoryDTO]:
        return await self.memory_repo.list_recent_messages(conversation_id, limit)

    async def add_memory(
        self,
        conversation_id: str,
        memory_content:str,
        memory_type: str,
    ) -> str:
        memory_id = str(uuid.uuid4())
        metadata = {}
        await self.memory_repo.add_memory(
            conversation_id=conversation_id,
            memory_content=memory_content,
            memory_type=memory_type,
            metadata=metadata,
            memory_id=memory_id,
        )

        if self.keyword_index is not None:
            self.keyword_index.add(
                memory_id,
                memory_content,
                conversation_id=conversation_id,
            )

        try:
            vector = await self.embedding.embed(memory_content)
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
            expected_revision=1,
        )

        if synced:
            await self.memory_repo.update_vector_sync_status(
                memory_id=memory_id,
                vector_sync_status="synced",
                expected_revision=1,
            )
        return memory_id

    async def update_memory(self, memory_id: str, update_content:dict[str,Any]) -> None:
        await self.memory_repo.update_memory(memory_id, **update_content)
        self._notify_index_work()

    async def delete_one_memory(self, memory_id: str) -> None:
        await self.memory_repo.delete_memory(memory_id)
        await self.vector_store.delete_embeddings([memory_id])
        if self.keyword_index is not None:
            self.keyword_index.remove(memory_id)
        self._notify_index_work()

    async def retrieve(
        self,
        query: str,
        keyword: str | None = None,
        k: int = 4,
        *,
        conversation_id: str | None = None,
        require_available: bool = False,
        min_vector_score: float | None = None,
        max_per_category: int | None = None,
        enable_recency_boost: bool = False,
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
        retrieval_succeeded = False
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
                retrieval_succeeded = True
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
                    if row.extra.get("status", "active") != "active":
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
                retrieval_succeeded = True
            except Exception:
                logger.exception("BM25 retrieval failed")

        if require_available and not retrieval_succeeded:
            raise RuntimeError("所有记忆检索来源均不可用，停止本轮记忆决策")

        # 索引只是候选来源；返回前以数据库中的有效状态和正文为准。
        now = datetime.now(timezone.utc)
        for memory_id in list(merged):
            item = merged[memory_id]
            if (
                min_vector_score is not None
                and item["bm25_rank"] is None
                and item["vector_score"] is not None
                and float(item["vector_score"]) < min_vector_score
            ):
                del merged[memory_id]
                continue
            row = await self.memory_repo.get_memory(memory_id)
            if (row is None or row.extra.get("status", "active") != "active"
                    or (conversation_id is not None and row.conversation_id != conversation_id)):
                del merged[memory_id]
                continue
            item["user_message"] = row.content
            item["memory_type"] = row.memory_type
            item["revision"] = row.revision
            item["updated_at"] = row.updated_at or row.created_at

        for item in merged.values():
            base_score = float(item["rrf_score"])
            if enable_recency_boost:
                multiplier = _recency_multiplier(
                    item.get("memory_type"),
                    item.get("updated_at"),
                    now,
                )
                item["score"] = base_score * multiplier
            else:
                item["score"] = base_score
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
                -float(item["score"]),
                min(
                    rank
                    for rank in (item["vector_rank"], item["bm25_rank"])
                    if rank is not None
                ),
                str(item["id"]),
            ),
        )
        selected = _apply_diversity_cap(
            ranked,
            k=k,
            max_per_category=max_per_category,
        )
        logger.info(
            "RRF retrieval completed: conversation_id=%s vector=%d bm25=%d unique=%d returned=%d",
            conversation_id,
            vector_count,
            bm25_count,
            len(merged),
            len(selected),
        )
        return selected

    async def list_pinned_memories(
        self,
        *,
        conversation_id: str | None = None,
        category_limits: Mapping[str, int] | None = None,
    ) -> list[dict[str, Any]]:
        """读取指定会话下需固定加载的最新核心记忆（如计划约束、科研画像）。"""
        limits = category_limits if category_limits is not None else _DEFAULT_PINNED_LIMITS
        pinned: list[dict[str, Any]] = []
        seen: set[str] = set()

        for memory_type, limit in limits.items():
            if limit <= 0:
                continue
            try:
                rows = await self.memory_repo.list_memories_by_status(
                    "active", memory_type=memory_type
                )
            except Exception:
                logger.exception("Failed to load pinned memories: type=%s", memory_type)
                continue

            filtered = [
                row
                for row in rows
                if row.content
                and row.extra.get("status", "active") == "active"
                and (conversation_id is None or row.conversation_id == conversation_id)
            ]
            filtered.sort(
                key=lambda row: str(row.updated_at or row.created_at or ""),
                reverse=True,
            )
            for row in filtered[:limit]:
                memory_id = str(row.id)
                if memory_id in seen:
                    continue
                seen.add(memory_id)
                pinned.append({
                    "id": memory_id,
                    "user_message": row.content,
                    "memory_type": row.memory_type,
                    "score": 1.0,
                    "source": "pinned",
                    "revision": row.revision,
                    "updated_at": row.updated_at or row.created_at,
                })
        return pinned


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
