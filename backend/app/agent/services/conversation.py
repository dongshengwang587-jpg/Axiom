from __future__ import annotations

import logging

from app.agent.domain.dto import ConversationDTO, MessageDTO
from app.agent.repositories.attachment import AttachmentRepo
from app.agent.repositories.conversation_repo import ConversationRepo
from app.agent.services.workspace import WorkSpaceService

logger = logging.getLogger(__name__)


class ConversationService:
    def __init__(
        self,
        db: ConversationRepo,
        *,
        workspace_service: WorkSpaceService | None = None,
        attachment_repo: AttachmentRepo | None = None,
    ):
        self.db = db
        self.workspace_service = workspace_service
        self.attachment_repo = attachment_repo

    async def get_or_create(self, conversation_id: str | None, title: str) -> ConversationDTO:
        if conversation_id:
            conversation = await self.db.get_conversation(conversation_id)
            if conversation is None:
                raise ValueError("会话不存在")
            return conversation
        conversation = await self.db.create_conversation(title)
        if self.workspace_service is not None:
            await self.workspace_service.ensure_workspace(conversation.id)
        return conversation

    async def cleanup_workspace_if_empty(self, conversation_id: str | None) -> bool:
        """若会话既无消息也无附件，则仅删除其工作区（保留会话记录）。"""
        if not conversation_id or self.workspace_service is None:
            return False
        messages = await self.db.list_messages(conversation_id, limit=1)
        if messages:
            return False
        if self.attachment_repo is not None:
            attachments = await self.attachment_repo.list_by_conversation(conversation_id)
            if attachments:
                return False
        return await self.workspace_service.remove_workspace(conversation_id)

    async def cleanup_empty_workspaces(
        self, *, exclude_conversation_id: str | None = None
    ) -> int:
        """清理除当前目标会话之外、无消息且无附件的空会话工作区。"""
        if self.workspace_service is None:
            return 0
        workspaces = await self.workspace_service.query_workspace(None)
        if not isinstance(workspaces, list):
            return 0
        cleaned = 0
        for item in workspaces:
            cid = item["conversation_id"]
            if exclude_conversation_id and cid == exclude_conversation_id:
                continue
            try:
                if await self.cleanup_workspace_if_empty(cid):
                    cleaned += 1
            except Exception:
                logger.exception("清理空会话工作区失败: conversation_id=%s", cid)
        return cleaned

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
