"""缓存事件总线 — 独立的缓存队列 + worker，与消息队列解耦。"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from app.agent.bus.events import SessionCacheEvent, SessionDeleteEvent

logger = logging.getLogger(__name__)

CacheEvent = SessionCacheEvent | SessionDeleteEvent
CacheHandler = Callable[[CacheEvent], Awaitable[None]]


class CacheBus:
    """管理长期记忆缓存的异步写入。

    职责边界：
    - 接收缓存事件（由 MemoryDecisionHandler 产生）
    - 后台 worker 消费队列，失败时重试一次
    - 完全独立于 MessageBus，生命周期由调用方控制
    """

    def __init__(self) -> None:
        self._queue: asyncio.Queue[CacheEvent] = asyncio.Queue()
        self._handler: CacheHandler | None = None
        self._running = False

    def set_handler(self, handler: CacheHandler) -> None:
        """注册缓存处理回调（由 bootstrap 层注入 MemoryService 逻辑）。"""
        self._handler = handler

    async def enqueue(self, event: CacheEvent) -> None:
        """入队缓存事件，立即返回，不阻塞主消息循环。"""
        await self._queue.put(event)

    async def run_forever(self) -> None:
        """后台任务：消费缓存队列。失败重试一次，不影响主流程。"""
        self._running = True
        while self._running:
            try:
                event = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue

            if self._handler is None:
                logger.warning("收到缓存事件但没有注册 handler，丢弃")
                self._queue.task_done()
                continue

            event_desc = (
                getattr(event, "conversation_key", None) or type(event).__name__
            )
            for attempt in (1, 2):
                try:
                    await self._handler(event)
                    break
                except Exception:
                    if attempt == 1:
                        logger.warning(f"缓存写入首次失败，重试中: {event_desc}")
                        await asyncio.sleep(1)
                    else:
                        logger.exception(f"缓存写入最终失败: {event_desc}")

            self._queue.task_done()

    def stop(self) -> None:
        self._running = False
