from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TypedDict, cast, AsyncGenerator

import aiosqlite

from app.agent.store.sqlstore.base import _JsonStore, ATTACHMENTS_SCHEMA, _json_dumps, _json_loads, _new_id, _utcnow, \
    row_to_dict, CONVERSATIONS_SCHEMA
from app.agent.domain.dto import AttachmentDTO


class AttachmentRow(TypedDict):
    id: str
    conversation_id: str
    message_id: str | None
    original_name: str
    storage_path: str
    upload_status: str
    size_bytes: int
    created_at: str
    updated_at: str

class AttachmentStore(_JsonStore):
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
            await conn.executescript(ATTACHMENTS_SCHEMA)
    async def drop_db(self) -> None:
        async with self._tx() as conn:
            await conn.executescript("""DROP TABLE IF EXISTS attachments;""")

    async def create_attachment(self,conversation_id:str,original_name: str, storage_path:str,upload_status: str,size_bytes:int)->str:
        """插入上传记录"""
        eid = _new_id()
        now = _utcnow()
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO attachments "
                "(id, conversation_id, message_id, original_name, storage_path, "
                "upload_status, size_bytes, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    eid, conversation_id, "None", original_name, storage_path,
                    upload_status, size_bytes, now, now,
                ),
            )
        return eid

    async def mark_ready(self, attach_id: str):
        """上传成功，更新状态"""
        async with self._tx() as conn:
            await conn.execute("UPDATE attachments SET upload_status = ? WHERE id = ?",
                               ("ready", attach_id))

    async def mark_failed(self, attach_id: str):
        """上传失败，更新状态"""
        async with self._tx() as conn:
            await conn.execute(f"UPDATE attachments SET upload_status = ? WHERE id = ?",
                               ("failed", attach_id))

    async def get_attachment(self,attach_id: str)->list[AttachmentDTO]:
        """根据附件ID查询单条记录"""
        conn = await self._get_conn()
        result = await conn.execute(
            f"SELECT * FROM attachments WHERE id = ?"
            "ORDER BY created_at DESC",
            (attach_id,)
        )
        rows = await result.fetchall()

        return [self._row_to_attachment(cast(AttachmentRow,row)) for row in map(row_to_dict, rows)]


    async def list_by_conversation(self,conversation_id: str):
        """依据会话ID获取对应会话的附件，支持按状态查询"""
        conn = await self._get_conn()
        result = await conn.execute(
            f"SELECT * FROM attachments WHERE conversation_id = ?",
            (conversation_id,)
        )
        rows = await result.fetchall()

        return [self._row_to_attachment(cast(AttachmentRow, row)) for row in map(row_to_dict, rows)]

    async def list_by_message(self,message_id: str):
        """查询某条历史消息关联的附件，支持按状态查询"""
        conn = await self._get_conn()
        result = await conn.execute(
            f"SELECT * FROM attachments WHERE message_id = ?"
            "ORDER BY created_at DESC",
            (message_id,)
        )
        rows = await result.fetchall()

        return [self._row_to_attachment(cast(AttachmentRow, row)) for row in map(row_to_dict, rows)]

    async def bind_to_message(self,attach_id:str, message_id: str):
        """发送消息时，将附件关联到消息"""
        async with self._tx() as conn:
            await conn.execute(f"UPDATE attachments SET message_id = ? WHERE id =?",
                               (message_id, attach_id))


    async def list_uploading(self)->list[AttachmentDTO]:
        """启动恢复时，查询未上传完的记录"""
        conn = await self._get_conn()
        result = await conn.execute(
            "SELECT * FROM attachments WHERE upload_status = ?"
            "ORDER BY created_at DESC",
            ("uploading",)
        )
        rows = await result.fetchall()

        return [self._row_to_attachment(cast(AttachmentRow, row)) for row in map(row_to_dict, rows)]

    @staticmethod
    def _row_to_attachment(row:AttachmentRow)->AttachmentDTO:
        return AttachmentDTO(id=row["id"],
                             conversation_id=row["conversation_id"],
                             message_id=row["message_id"],
                             original_name=row["original_name"],
                             storage_path=row["storage_path"],
                             upload_status=row["upload_status"],
                             size_bytes=row["size_bytes"],
                             created_at=row["created_at"],
                             updated_at=row["updated_at"]
                             )
