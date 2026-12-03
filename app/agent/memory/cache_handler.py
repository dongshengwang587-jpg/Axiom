import logging
from collections.abc import Awaitable, Callable

from app.agent.bus.events import SessionCacheEvent, SessionDeleteEvent
from app.agent.memory.memory import MemoryService

logger = logging.getLogger(__name__)


def make_cache_handler(
    memory_service: MemoryService,
) -> Callable[[SessionCacheEvent | SessionDeleteEvent], Awaitable[None]]:
    """创建会话缓存处理器。MemoryService 持有 VectorStore + Embedding。"""

    async def handle(event: SessionCacheEvent | SessionDeleteEvent) -> None:
        if isinstance(event, SessionCacheEvent):
            await memory_service.add_memory(
                event.conversation_id,
                event.user_message,
                event.assistant_response,
                "episode",
            )
        else:
            await memory_service.delete_one_memory(event.delete_ids)
            logger.info("memory deleted: id=%s", event.delete_ids)

    return handle
