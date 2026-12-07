"""基于 SQLite BLOB 的本地向量存储与余弦相似度检索实现。"""

from __future__ import annotations

import asyncio
import logging
import math
import sys
from array import array
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import aiosqlite

from app.agent.llm.errors import VectorStoreUnavailableError
from app.agent.store.sqlstore.base import (
    _JsonStore,
    _json_loads,
    _utcnow,
)
from app.agent.store.vectorstore.base import VectorMatch, VectorStore
from app.agent.store.sqlstore.memory_schema import migrate_memory_schema

try:
    import numpy as _np
except ImportError:  # pragma: no cover - 无 numpy 环境自动回退纯 Python
    _np = None

logger = logging.getLogger(__name__)

_FLOAT32_BYTES = 4


def _normalize_vector(values: Sequence[float]) -> list[float] | None:
    """将输入向量做 L2 归一化；空向量、含 NaN/Inf 或零向量返回 None。"""
    if not values:
        return None
    floats: list[float] = []
    norm_sq = 0.0
    for v in values:
        fv = float(v)
        if not math.isfinite(fv):
            return None
        floats.append(fv)
        norm_sq += fv * fv
    if norm_sq <= 0.0:
        return None
    inv_norm = 1.0 / math.sqrt(norm_sq)
    return [fv * inv_norm for fv in floats]


def _encode_float32_le(values: Sequence[float]) -> bytes:
    """编码为小端序 float32 字节流。"""
    arr = array("f", values)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def _decode_float32_le(blob: bytes, expected_dim: int) -> array | None:
    """从小端序 float32 字节流解码；字节长度不匹配时返回 None。"""
    if len(blob) != expected_dim * _FLOAT32_BYTES:
        return None
    arr = array("f")
    arr.frombytes(blob)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr


def _score_candidates(
    query_norm: list[float],
    blobs: list[bytes],
    dim: int,
) -> list[float | None]:
    """计算已归一化 query 与一批候选向量的点积（即余弦相似度）。"""
    if not blobs:
        return []

    expected_bytes = dim * _FLOAT32_BYTES
    if _np is not None:
        valid_indices: list[int] = []
        valid_vectors: list[Any] = []
        for idx, blob in enumerate(blobs):
            if len(blob) == expected_bytes:
                valid_indices.append(idx)
                valid_vectors.append(_np.frombuffer(blob, dtype="<f4"))
        scores: list[float | None] = [None] * len(blobs)
        if not valid_vectors:
            return scores
        matrix = _np.vstack(valid_vectors)
        query_arr = _np.asarray(query_norm, dtype="<f4")
        dots = matrix @ query_arr
        for idx, score in zip(valid_indices, dots.tolist(), strict=True):
            scores[idx] = float(score)
        return scores

    scores = []
    for blob in blobs:
        vec = _decode_float32_le(blob, dim)
        if vec is None:
            scores.append(None)
            continue
        scores.append(float(sum(a * b for a, b in zip(vec, query_norm))))
    return scores


class SqliteVectorStore(_JsonStore, VectorStore):
    """将归一化 float32 向量存储在 SQLite `memory_vectors` 表中的 VectorStore 实现。"""

    def __init__(self, db_path: str = "training_agent.db", dimension: int = 1024) -> None:
        super().__init__(db_path)
        self.dimension = dimension
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def _tx(self) -> AsyncIterator[aiosqlite.Connection]:
        async with self._lock:
            conn = await self._get_conn()
            try:
                await conn.execute("BEGIN IMMEDIATE")
                yield conn
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise

    async def init_store(self) -> None:
        try:
            async with self._lock:
                await migrate_memory_schema(await self._get_conn())
        except aiosqlite.Error as exc:
            raise VectorStoreUnavailableError(
                f"Failed to initialize SQLite vector store: {exc}"
            ) from exc

    async def upsert_embedding(
        self,
        *,
        memory_id: str,
        conversation_id: str,
        embedding: Sequence[float],
        embedding_model: str = "",
        expected_revision: int | None = None,
    ) -> bool:
        if not memory_id or not conversation_id:
            logger.warning("Skipping vector upsert due to empty memory_id or conversation_id")
            return False

        normalized = _normalize_vector(embedding)
        if normalized is None:
            logger.warning(
                "Skipping vector upsert due to invalid embedding: memory_id=%s",
                memory_id,
            )
            return False

        blob = _encode_float32_le(normalized)
        dim = len(normalized)
        now = _utcnow()

        try:
            async with self._tx() as conn:
                cursor = await conn.execute(
                    "INSERT INTO memory_vectors "
                    "(memory_id, conversation_id, embedding, embedding_dim, embedding_model, updated_at, memory_revision) "
                    "SELECT id, conversation_id, ?, ?, ?, ?, revision FROM memory_entries "
                    "WHERE id = ? AND conversation_id = ? AND status = 'active' "
                    "AND (? IS NULL OR revision = ?) "
                    "ON CONFLICT(memory_id) DO UPDATE SET "
                    "conversation_id = excluded.conversation_id, "
                    "embedding = excluded.embedding, "
                    "embedding_dim = excluded.embedding_dim, "
                    "embedding_model = excluded.embedding_model, "
                    "memory_revision = excluded.memory_revision, "
                    "updated_at = excluded.updated_at",
                    (blob, dim, embedding_model or "", now, memory_id, conversation_id,
                     expected_revision, expected_revision),
                )
                if not cursor.rowcount:
                    return False
                await conn.execute(
                    "UPDATE memory_entries SET vector_sync_status = 'synced' WHERE id = ?", (memory_id,),
                )
            return True
        except aiosqlite.Error as exc:
            logger.error(
                "SQLite vector upsert failed: memory_id=%s error=%s",
                memory_id,
                exc,
                exc_info=True,
            )
            return False

    async def similarity_search(
        self,
        query_embedding: Sequence[float],
        *,
        k: int,
        conversation_id: str | None = None,
        memory_type: str | None = None,
        embedding_model: str | None = None,
    ) -> list[VectorMatch]:
        if k <= 0:
            return []

        query_norm = _normalize_vector(query_embedding)
        if query_norm is None:
            logger.warning("Skipping vector similarity search due to invalid query embedding")
            return []

        dim = len(query_norm)
        clauses = ["m.status = 'active'", "v.embedding_dim = ?",
                   "v.memory_revision = m.revision", "v.conversation_id = m.conversation_id"]
        params: list[Any] = [dim]

        if conversation_id is not None:
            clauses.append("v.conversation_id = ?")
            params.append(conversation_id)
        if memory_type is not None:
            clauses.append("m.memory_type = ?")
            params.append(memory_type)
        if embedding_model:
            clauses.append("(v.embedding_model = ? OR v.embedding_model = '')")
            params.append(embedding_model)

        sql = (
            "SELECT v.memory_id, v.conversation_id, v.embedding, "
            "m.content, m.memory_type, m.metadata_json, m.created_at, m.revision "
            "FROM memory_vectors AS v "
            "INNER JOIN memory_entries AS m ON m.id = v.memory_id "
            f"WHERE {' AND '.join(clauses)}"
        )

        try:
            async with self._lock:
                conn = await self._get_conn()
                async with conn.execute(sql, params) as cursor:
                    rows = await cursor.fetchall()
        except aiosqlite.Error as exc:
            raise VectorStoreUnavailableError(
                f"SQLite vector similarity search failed: {exc}"
            ) from exc

        if not rows:
            return []

        blobs = [bytes(row["embedding"]) for row in rows]
        scores = _score_candidates(query_norm, blobs, dim)

        matches: list[VectorMatch] = []
        for row, score in zip(rows, scores, strict=True):
            if score is None:
                logger.warning(
                    "Corrupted embedding blob skipped: memory_id=%s",
                    row["memory_id"],
                )
                continue
            raw_meta = _json_loads(row["metadata_json"])
            meta: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
            content = str(row["content"] or "")
            meta.setdefault("user_message", content)
            meta.setdefault("assistant_response", "")
            meta["content"] = content
            meta["conversation_id"] = str(row["conversation_id"])
            meta["memory_type"] = str(row["memory_type"])
            meta["revision"] = row["revision"]
            if row["created_at"] is not None:
                meta.setdefault("create_time", str(row["created_at"]))

            matches.append(
                VectorMatch(
                    id=str(row["memory_id"]),
                    score=float(score),
                    metadata=meta,
                )
            )

        matches.sort(key=lambda item: (-item.score, item.id))
        return matches[:k]

    async def delete_embeddings(self, ids: Sequence[str]) -> bool:
        clean_ids = [item for item in ids if item]
        if not clean_ids:
            return True

        placeholders = ", ".join("?" for _ in clean_ids)
        try:
            async with self._tx() as conn:
                await conn.execute(
                    f"DELETE FROM memory_vectors WHERE memory_id IN ({placeholders})",
                    clean_ids,
                )
            return True
        except aiosqlite.Error as exc:
            logger.error(
                "SQLite vector delete failed: ids=%s error=%s",
                clean_ids,
                exc,
                exc_info=True,
            )
            return False

    async def close(self) -> None:
        async with self._lock:
            await super().close()
