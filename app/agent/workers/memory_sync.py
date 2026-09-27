from __future__ import annotations

import asyncio
import logging

from app.agent.memory.retry import MemoryRetryService

logger = logging.getLogger(__name__)


class MemorySyncWorker:
  """周期性同步尚未写入 VectorStore 的记忆。"""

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
      self._running = False

  async def run_forever(self) -> None:
      if self._running:
          return

      self._running = True
      self._stop_event.clear()

      try:
          while not self._stop_event.is_set():
              await self._run_once_safely()
              await self._wait_for_next_run()
      finally:
          self._running = False

  async def _run_once_safely(self) -> None:
      try:
          result = await self._retry_service.retry_pending_and_failed()
          logger.info(
              "Memory synchronization completed: "
              "scanned=%d synced=%d failed=%d",
              result.scanned,
              result.synced,
              result.failed,
          )
      except asyncio.CancelledError:
          raise
      except Exception:
          # 单次执行失败不能导致整个后台 worker 退出。
          logger.exception("Memory synchronization task failed")

  async def _wait_for_next_run(self) -> None:
      try:
          await asyncio.wait_for(
              self._stop_event.wait(),
              timeout=self._interval_seconds,
          )
      except asyncio.TimeoutError:
          pass

  def stop(self) -> None:
      self._stop_event.set()