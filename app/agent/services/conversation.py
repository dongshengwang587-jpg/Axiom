from __future__ import annotations

from sqlalchemy.util import await_only

from app.agent.domain.dto import ConversationDTO, MessageDTO
from app.agent.repositories.conversation_repo import ConversationRepo


class ConversationService:
    def __init__(self, db: ConversationRepo):
        self.db = db

    async def get_or_create(self, conversation_id: str | None, title: str) -> ConversationDTO:
        if conversation_id:
            conversation = await self.db.get_conversation(conversation_id)
            if conversation is None:
                raise ValueError("会话不存在")
            return conversation
        return await self.db.create_conversation(title)

    async def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        metadata: dict | None = None,
    ) -> MessageDTO:
        return await self.db.add_message(conversation_id, role, content, metadata)

    async def list_recent(
        self, limit: int = 50, *, include_empty: bool = False
    ) -> list[ConversationDTO]:
        return await self.db.list_conversations(limit, include_empty=include_empty)

    async def list_messages(self, conversation_id: str) -> list[MessageDTO]:
        return await self.db.list_messages(conversation_id)
