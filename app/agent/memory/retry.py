from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from app.agent.embedding.base import EmbeddingClient
from app.agent.store.vectorstore.base import VectorStore
from app.agent.repositories.memory import MemoryRepo

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MemoryRetryResult:
    scanned: int = 0
    synced: int = 0
    failed: int = 0


class MemoryRetryService:
    """Retry memories that have not yet been synchronized to VectorStore."""

    def __init__(
        self,
        *,
        memory_repo: MemoryRepo,
        vector_store: VectorStore,
        embedding: EmbeddingClient,
        max_attempts: int = 3,
        initial_backoff_seconds: float = 1.0,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be greater than 0")
        if initial_backoff_seconds < 0:
            raise ValueError(
                "initial_backoff_seconds must be greater than or equal to 0"
            )

        self._memory_repo = memory_repo
        self._vector_store = vector_store
        self._embedding = embedding
        self._max_attempts = max_attempts
        self._initial_backoff_seconds = initial_backoff_seconds

    async def retry_pending_and_failed(self) -> MemoryRetryResult:
        """Retry all memories whose vector synchronization is pending or failed."""
        memories = await self._memory_repo.list_memories_for_vector_retry()
        synced_count = 0
        failed_count = 0

        for memory in memories:
            if await self.retry_one(memory.id):
                synced_count += 1
            else:
                failed_count += 1

        return MemoryRetryResult(
            scanned=len(memories),
            synced=synced_count,
            failed=failed_count,
        )

    async def retry_one(self, memory_id: str) -> bool:
        """Synchronize one memory and return whether it succeeded."""
        memory = await self._memory_repo.get_memory(memory_id)
        if memory is None:
            logger.warning(
                "Memory retry skipped because memory does not exist: id=%s",
                memory_id,
            )
            return False

        if memory.extra.get("status") != "active":
            logger.info(
                "Memory retry skipped because memory is not active: id=%s status=%s",
                memory_id,
                memory.extra.get("status"),
            )
            return False

        metadata = self._build_vector_metadata(memory)
        for attempt in range(1, self._max_attempts + 1):
            try:
                vector = await self._embedding.embed(
                    memory.content,
                )
                result = self._vector_store.insert_embedding(
                    vectors=[(memory.id, vector, metadata)],
                )
                if result:
                    await self._memory_repo.update_vector_sync_status(memory.id, "synced")
                    logger.info(
                        "Memory vector synchronization succeeded: id=%s attempt=%d",
                        memory.id,
                        attempt,
                    )
                    return True

                logger.warning(
                    "Memory vector synchronization failed: "
                    "id=%s attempt=%d/%d result=%r",
                    memory.id,
                    attempt,
                    self._max_attempts,
                    result,
                )
            except Exception:
                logger.exception(
                    "Memory vector synchronization failed: id=%s attempt=%d/%d",
                    memory.id,
                    attempt,
                    self._max_attempts,
                )

            if attempt < self._max_attempts:
                await asyncio.sleep(self._backoff_seconds(attempt))

        await self._memory_repo.update_vector_sync_status(memory.id, "failed")
        logger.error(
            "Memory vector synchronization exhausted retries: id=%s",
            memory.id,
        )
        return False

    def _backoff_seconds(self, attempt: int) -> float:
        """Return exponential backoff delay: 1s, 2s, 4s, and so on."""
        return self._initial_backoff_seconds * (2 ** (attempt - 1))

    @staticmethod
    def _build_vector_metadata(memory: Any) -> dict[str, Any]:
        metadata = dict(memory.metadata or {})
        metadata.update(
            {
                "content": memory.content,
                "memory_type": memory.memory_type,
                "conversation_id": memory.conversation_id,
            }
        )
        return metadata
