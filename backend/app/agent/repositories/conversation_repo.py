from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from app.agent.domain.dto import ConversationDTO, MessageDTO


@runtime_checkable
class ConversationRepo(Protocol):
    """会话聚合根的读写接口。"""

    async def create_conversation(self, title: str = "新会话") -> ConversationDTO: ...
    async def get_conversation(self, conversation_id: str) -> ConversationDTO | None: ...
    async def list_conversations(
        self, limit: int = 50, *, include_empty: bool = False
    ) -> list[ConversationDTO]: ...
    async def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> MessageDTO: ...
    async def get_message(self, message_id: str) -> MessageDTO | None: ...
    async def list_messages(self, conversation_id: str, limit: int = 100) -> list[MessageDTO]: ...
    async def list_recent_messages(
        self, conversation_id: str, limit: int = 12
    ) -> list[MessageDTO]: ...
