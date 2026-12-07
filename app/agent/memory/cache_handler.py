from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from app.agent.bus.events import (
    MemoryDecisionEvent,
    SessionCacheEvent,
    SessionDeleteEvent,
    SessionUpdateEvent,
)
from app.agent.memory.memory import MemoryService

logger = logging.getLogger(__name__)

CacheEvent = (
    MemoryDecisionEvent
    | SessionCacheEvent
    | SessionDeleteEvent
    | SessionUpdateEvent
)


def make_cache_handler(
    memory_service: MemoryService,
) -> Callable[[CacheEvent], Awaitable[Any]]:
    """创建记忆事件消费处理器：新路径整批调用 apply_decision，兼容期保留旧事件分支。"""

    async def handle(event: CacheEvent) -> Any:
        if isinstance(event, MemoryDecisionEvent):
            return await memory_service.apply_decision(event)
        if isinstance(event, SessionCacheEvent):
            return await memory_service.add_memory(
                event.conversation_id,
                event.memory_content,
                event.memory_type,
            )
        if isinstance(event, SessionDeleteEvent):
            await memory_service.delete_one_memory(event.delete_ids)
            logger.info("memory deleted: id=%s", event.delete_ids)
            return None
        if isinstance(event, SessionUpdateEvent):
            await memory_service.update_memory(
                event.update_ids,
                event.update_content,
            )
            return None
        raise TypeError(f"Unsupported cache event type: {type(event).__name__}")

    return handle
