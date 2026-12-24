from __future__ import annotations

import asyncio
import logging

from app.agent.memory.retry import MemoryRetryService

logger = logging.getLogger(__name__)


class MemorySyncWorker:
    """周期性及按需唤醒消费 memory_index_jobs，同步 BM25 与向量索引。"""

    def __init__(
        self,
        retry_service: MemoryRetryService,
        *,
        interval_seconds: float = 60.0,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be greater than 0")

        self._retry_service = retry_service
        self._interval_seconds = interval_seconds
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._running = False

    def notify(self) -> None:
        """唤醒后台 worker 立即消费新产生的索引任务。"""
        self._wake_event.set()

    async def run_forever(self) -> None:
        if self._running:
            return

        self._running = True
        self._stop_event.clear()

        try:
            while not self._stop_event.is_set():
                self._wake_event.clear()
                await self._run_once_safely()
                if self._wake_event.is_set():
                    continue
                await self._wait_for_next_run()
        finally:
            self._running = False

    async def _run_once_safely(self) -> None:
        try:
            result = await self._retry_service.retry_pending_and_failed()
            if result.scanned:
                logger.info(
                    "Memory index synchronization completed: "
                    "scanned=%d synced=%d failed=%d",
                    result.scanned,
                    result.synced,
                    result.failed,
                )
            if result.scanned >= 100:
                # 默认批次已满，及时继续消费积压任务；到期时间避免失败任务忙重试。
                self.notify()
        except asyncio.CancelledError:
            raise
        except Exception:
            # 单次执行失败不能导致整个后台 worker 退出。
            logger.exception("Memory index synchronization task failed")

    async def _wait_for_next_run(self) -> None:
        stop_task = asyncio.create_task(self._stop_event.wait())
        wake_task = asyncio.create_task(self._wake_event.wait())
        try:
            _, pending = await asyncio.wait(
                (stop_task, wake_task),
                timeout=self._interval_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        except asyncio.CancelledError:
            for task in (stop_task, wake_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(stop_task, wake_task, return_exceptions=True)
            raise

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
