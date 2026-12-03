"""对话领域存储：conversations + messages。"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import aiosqlite

from app.agent.domain.dto import ConversationDTO, MessageDTO
from app.agent.store.sqlstore.base import _JsonStore, _json_dumps, _json_loads, _new_id, _utcnow, CONVERSATIONS_SCHEMA,row_to_dict


class ConversationStore(_JsonStore):
    def __init__(self, db_path: str) -> None:
        super().__init__(db_path)
        self.lock = asyncio.Lock()

    @asynccontextmanager
    async def _tx(self) -> AsyncGenerator[aiosqlite.Connection, None]:
        async with self.lock:
            async with super()._tx() as conn:
                yield conn

    async def init_db(self) -> None:
        async with self._tx() as conn:
            await conn.executescript(CONVERSATIONS_SCHEMA)

    async def drop_db(self) -> None:
        async with self._tx() as conn:
            await conn.executescript("""DROP TABLE IF EXISTS messages; DROP TABLE IF EXISTS conversations;""")

    async def create_conversation(self, title: str = "新会话") -> ConversationDTO:
        cid = _new_id()
        now = _utcnow()
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (cid, title[:200], now, now),
            )
        return await self.get_conversation(cid)  # type: ignore[return-value]

    async def get_conversation(self, conversation_id: str) -> ConversationDTO | None:
        conn = await self._get_conn()
        result = await conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        )
        row = await result.fetchone()
        if row is None:
            return None

        d = row_to_dict(row)
        return ConversationDTO(
            id=d.get("id"), title=d.get("title"),
            created_at=d.get("created_at"), updated_at=d.get("updated_at"),
        )

    async def list_conversations(
        self, limit: int = 50, *, include_empty: bool = False
    ) -> list[ConversationDTO]:
        conn = await self._get_conn()
        query = "SELECT c.* FROM conversations AS c"
        if not include_empty:
            query += (
                " WHERE EXISTS ("
                "SELECT 1 FROM messages AS m WHERE m.conversation_id = c.id"
                ")"
            )
        query += " ORDER BY c.updated_at DESC LIMIT ?"
        result = await conn.execute(
            query, (limit,)
        )
        rows = await result.fetchall()

        result = [
            ConversationDTO(id=r.get("id"), title=r.get("title"),
                            created_at=r.get("created_at"), updated_at=r.get("updated_at"))
            for r in map(row_to_dict,rows)
        ]
        result.reverse()

        return result

    async def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> MessageDTO:
        mid = _new_id()
        now = _utcnow()
        meta = _json_dumps(metadata or {})
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO messages (id, conversation_id, role, content, metadata_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (mid, conversation_id, role, content, meta, now),
            )
            await conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            # 消息和附件关联同一事务提交，避免附件绑定失败却已留下半条消息。
            for attachment in (metadata or {}).get("attachments", []) if role == "user" else []:
                cursor = await conn.execute(
                    "UPDATE attachments SET message_id = ?, updated_at = ? "
                    "WHERE id = ? AND conversation_id = ? AND upload_status = 'ready' "
                    "AND (message_id IS NULL OR message_id IN ('None', ''))",
                    (mid, now, attachment["id"], conversation_id),
                )
                if cursor.rowcount != 1:
                    raise ValueError("附件已被使用或不可用，请重新上传")
        return await self.get_message(mid)  # type: ignore[return-value]

    async def get_message(self, message_id: str) -> MessageDTO | None:
        conn = await self._get_conn()
        result = await conn.execute(
            "SELECT * FROM messages WHERE id = ?", (message_id,)
        )
        row = await result.fetchone()
        if row is None:
            return None

        d = row_to_dict(row)
        return MessageDTO(
            id=d.get("id"), conversation_id=d.get("conversation_id"),
            role=d.get("role"), content=d.get("content"),
            metadata=_json_loads(d.get("metadata_json")),
            created_at=d.get("created_at"),
        )

    async def list_messages(self, conversation_id: str, limit: int = 100) -> list[MessageDTO]:
        conn = await self._get_conn()
        result = await conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC LIMIT ?",
            (conversation_id, limit),
        )
        rows = await result.fetchall()
        return [self._row_to_message(r) for r in map(row_to_dict,rows)]

    async def list_recent_messages(self, conversation_id: str, limit: int = 12) -> list[MessageDTO]:
        conn = await self._get_conn()
        result = await conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at DESC LIMIT ?",
            (conversation_id, limit),
        )
        rows = await result.fetchall()
        result = [self._row_to_message(r) for r in map(row_to_dict,rows)]
        result.reverse()
        return result

    @staticmethod
    def _row_to_message(row: dict) -> MessageDTO:
        return MessageDTO(
            id=row.get("id"), conversation_id=row.get("conversation_id"),
            role=row.get("role"), content=row.get("content"),
            metadata=_json_loads(row.get("metadata_json")),
            created_at=row.get("created_at"),
        )
