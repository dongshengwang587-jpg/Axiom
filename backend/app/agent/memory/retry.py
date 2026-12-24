from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from app.agent.domain.memory_decision import MemoryIndexJob
from app.agent.embedding.base import EmbeddingClient
from app.agent.memory.keyword_index import KeywordIndex
from app.agent.repositories.memory import MemoryRepo
from app.agent.store.vectorstore.base import VectorStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MemoryRetryResult:
    scanned: int = 0
    synced: int = 0
    failed: int = 0


class MemoryRetryService:
    """消费 memory_index_jobs，异步同步 BM25 与本地向量索引。"""

    def __init__(
        self,
        *,
        memory_repo: MemoryRepo,
        vector_store: VectorStore,
        embedding: EmbeddingClient,
        keyword_index: KeywordIndex | None = None,
        max_attempts: int = 8,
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
        self._keyword_index = keyword_index
        self._max_attempts = max_attempts
        self._initial_backoff_seconds = initial_backoff_seconds
        self._sync_lock = asyncio.Lock()

    async def retry_pending_and_failed(self, limit: int = 100) -> MemoryRetryResult:
        """消费所有到期未完成的 memory_index_jobs（BM25 批处理 + 向量逐条同步）。"""
        return await self.process_pending_index_jobs(limit=limit)

    async def process_pending_index_jobs(self, limit: int = 100) -> MemoryRetryResult:
        if limit < 1:
            raise ValueError("limit must be greater than 0")
        # 同一进程的定时扫描与手动触发不能同时更新内存索引。
        async with self._sync_lock:
            return await self._process_pending_index_jobs(limit)

    async def _process_pending_index_jobs(self, limit: int) -> MemoryRetryResult:
        jobs = await self._memory_repo.list_pending_index_jobs(limit=limit)
        if not jobs:
            return MemoryRetryResult()

        bm25_jobs = [job for job in jobs if job.index_type == "bm25"]
        vector_jobs = [job for job in jobs if job.index_type == "vector"]

        synced_count = 0
        failed_count = 0

        if bm25_jobs:
            bm25_synced, bm25_failed = await self._process_bm25_batch(bm25_jobs)
            synced_count += bm25_synced
            failed_count += bm25_failed

        for job in vector_jobs:
            if await self._process_vector_job(job):
                synced_count += 1
            else:
                failed_count += 1

        return MemoryRetryResult(
            scanned=len(jobs),
            synced=synced_count,
            failed=failed_count,
        )

    async def _process_bm25_batch(
        self,
        jobs: list[MemoryIndexJob],
    ) -> tuple[int, int]:
        if self._keyword_index is None:
            for job in jobs:
                await self._memory_repo.finish_index_job(job.job_id)
            return len(jobs), 0

        upserts_by_id: dict[str, tuple[str, str]] = {}
        removals: set[str] = set()

        try:
            for job in jobs:
                row = await self._memory_repo.get_memory(job.memory_id)
                if row is None or row.extra.get("status") != "active":
                    upserts_by_id.pop(job.memory_id, None)
                    removals.add(job.memory_id)
                    continue
                if row.revision < job.memory_revision:
                    # 异常超前版本不覆盖当前内存索引
                    continue
                removals.discard(job.memory_id)
                upserts_by_id[row.id] = (row.content, row.conversation_id)

            if upserts_by_id or removals:
                upserts = [
                    (mid, content, cid)
                    for mid, (content, cid) in upserts_by_id.items()
                ]
                self._keyword_index.apply_changes(upserts, list(removals))

            for job in jobs:
                await self._memory_repo.finish_index_job(job.job_id)
            return len(jobs), 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("BM25 batch index synchronization failed")
            retry_delay = self._retry_delay_for(jobs[0].attempt_count)
            for job in jobs:
                await self._memory_repo.fail_index_job(
                    job.job_id,
                    str(exc),
                    max_attempts=self._max_attempts,
                    retry_delay=retry_delay,
                )
            return 0, len(jobs)

    async def _process_vector_job(self, job: MemoryIndexJob) -> bool:
        try:
            row = await self._memory_repo.get_memory(job.memory_id)
            # 1. 数据库已不存在或已失效：以数据库为准清理向量索引
            if row is None or row.extra.get("status") != "active":
                deleted = await self._vector_store.delete_embeddings([job.memory_id])
                if not deleted:
                    await self._memory_repo.fail_index_job(
                        job.job_id,
                        "Vector store delete_embeddings returned False",
                        max_attempts=self._max_attempts,
                        retry_delay=self._retry_delay_for(job.attempt_count),
                    )
                    return False
                await self._memory_repo.finish_index_job(job.job_id)
                return True

            # 2. 过期版本任务：数据库已推进到更新 revision，结束旧任务不再写入旧内容
            if job.memory_revision != row.revision:
                logger.info(
                    "Skipping stale vector index job: job_id=%s memory_id=%s job_rev=%d current_rev=%d",
                    job.job_id,
                    job.memory_id,
                    job.memory_revision,
                    row.revision,
                )
                await self._memory_repo.finish_index_job(job.job_id)
                return True

            # 3. 当前版本活跃记忆：生成 Embedding 并带 expected_revision 写入向量表
            embedding_model = str(getattr(self._embedding, "model_name", "") or "")
            vector = await self._embedding.embed(row.content)
            if not vector:
                await self._mark_vector_job_failed(
                    job,
                    row.revision,
                    "Embedding client returned empty vector",
                )
                return False

            upserted = await self._vector_store.upsert_embedding(
                memory_id=row.id,
                conversation_id=row.conversation_id,
                embedding=vector,
                embedding_model=embedding_model,
                expected_revision=row.revision,
            )
            if upserted:
                await self._memory_repo.update_vector_sync_status(
                    row.id,
                    "synced",
                    expected_revision=row.revision,
                )
                await self._memory_repo.finish_index_job(job.job_id)
                return True

            # 写入返回 False：检查是否在 Embedding 期间发生版本变更或失效
            latest = await self._memory_repo.get_memory(job.memory_id)
            if (
                latest is None
                or latest.extra.get("status") != "active"
                or latest.revision != job.memory_revision
            ):
                logger.info(
                    "Vector write skipped because memory changed concurrently: memory_id=%s job_rev=%d",
                    job.memory_id,
                    job.memory_revision,
                )
                await self._memory_repo.finish_index_job(job.job_id)
                return True

            await self._mark_vector_job_failed(
                job,
                row.revision,
                "Vector store upsert_embedding returned False",
            )
            return False
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception(
                "Vector index job failed: job_id=%s memory_id=%s",
                job.job_id,
                job.memory_id,
            )
            await self._mark_vector_job_failed(job, job.memory_revision, str(exc))
            return False

    async def _mark_vector_job_failed(
        self,
        job: MemoryIndexJob,
        expected_revision: int,
        error: str,
    ) -> None:
        await self._memory_repo.fail_index_job(
            job.job_id,
            error,
            max_attempts=self._max_attempts,
            retry_delay=self._retry_delay_for(job.attempt_count),
        )
        try:
            await self._memory_repo.update_vector_sync_status(
                job.memory_id,
                "failed",
                expected_revision=expected_revision,
            )
        except Exception:
            logger.debug(
                "Unable to update vector_sync_status=failed for memory_id=%s",
                job.memory_id,
            )

    def _retry_delay_for(self, current_attempts: int) -> float | None:
        if self._initial_backoff_seconds == 0:
            return 0.0
        return min(self._initial_backoff_seconds * (2 ** current_attempts), 300.0)

    async def retry_one(self, memory_id: str) -> bool:
        """兼容接口：立即为单条活跃记忆补算并写入本地向量。"""
        memory = await self._memory_repo.get_memory(memory_id)
        if memory is None or memory.extra.get("status") != "active":
            return False

        embedding_model = str(getattr(self._embedding, "model_name", "") or "")
        for attempt in range(1, self._max_attempts + 1):
            try:
                vector = await self._embedding.embed(memory.content)
                result = await self._vector_store.upsert_embedding(
                    memory_id=memory.id,
                    conversation_id=memory.conversation_id,
                    embedding=vector,
                    embedding_model=embedding_model,
                    expected_revision=memory.revision,
                )
                if result:
                    await self._memory_repo.update_vector_sync_status(
                        memory.id,
                        "synced",
                        expected_revision=memory.revision,
                    )
                    return True
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Memory vector synchronization failed: id=%s attempt=%d/%d",
                    memory.id,
                    attempt,
                    self._max_attempts,
                )

            if attempt < self._max_attempts:
                await asyncio.sleep(self._backoff_seconds(attempt))

        await self._memory_repo.update_vector_sync_status(
            memory.id,
            "failed",
            expected_revision=memory.revision,
        )
        return False

    def _backoff_seconds(self, attempt: int) -> float:
        """Return exponential backoff delay: 1s, 2s, 4s, and so on."""
        return self._initial_backoff_seconds * (2 ** (attempt - 1))
