from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from app.agent.domain.dto import MemoryDTO


@runtime_checkable
class MemoryRepo(Protocol):
    """记忆聚合根的读写接口。"""

    async def add_memory(
        self,
        conversation_id: str,
        content: str,
        *,
        memory_type: str = "fact",
        metadata: dict[str, Any] | None = None,
        memory_id: str,
    ) -> str: ...
    async def get_memory(self, memory_id: str) -> MemoryDTO | None: ...
    async def update_memory(self, memory_id: str, **fields: Any) -> bool:...
    async def delete_memory(self, memory_id: str) -> bool: ...
    async def list_memories_by_status(
        self, status:str, memory_type: str | None = None
    ) -> list[MemoryDTO]: ...
    async def list_memories_by_vector_sync_status(
        self,vector_sync_status:str, memory_type: str | None = None
    ) -> list[MemoryDTO]: ...
    async def list_memories_for_vector_retry(self) -> list[MemoryDTO]:...
    async def update_vector_sync_status(
            self,
            memory_id: str,
            vector_sync_status: str,
    ) -> bool: ...
    async def list_all_memories(self) -> list[MemoryDTO]: ...
    async def search_by_text(self, keyword: str, limit: int = 20) -> list[MemoryDTO]: ...
    async def list_recent_messages(
        self, conversation_id: str, limit: int = 12
    ) -> list[MemoryDTO]: ...
