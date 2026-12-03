"""记忆领域存储：memory_entries。"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import aiosqlite

from app.agent.domain.dto import MemoryDTO
from app.agent.store.sqlstore.base import _JsonStore, _json_dumps, _json_loads, _utcnow, MEMORY_SCHEMA, row_to_dict


class MemoryStore(_JsonStore):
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
            await conn.executescript(MEMORY_SCHEMA)

    async def drop_db(self) -> None:
        async with self._tx() as conn:
            await conn.executescript(
                "DROP TABLE IF EXISTS memory_vectors; DROP TABLE IF EXISTS memory_entries;"
            )

    async def add_memory(
        self,
        conversation_id: str,
        content: str,
        *,
        memory_type: str = "fact",
        metadata: dict[str, Any] | None = None,
        memory_id: str,
    ) -> str:
        memory_id = memory_id
        now = _utcnow()
        meta = _json_dumps(metadata or {})
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO memory_entries (id, conversation_id, content, memory_type, "
                "metadata_json, status, vector_sync_status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (memory_id, conversation_id, content, memory_type, meta, "active","pending", now, now),
            )
        return memory_id

    async def get_memory(self, memory_id: str) -> MemoryDTO | None:
        conn = await self._get_conn()
        result = await conn.execute(
            "SELECT * FROM memory_entries WHERE id = ?", (memory_id,)
        )
        row = await result.fetchone()
        if row is None:
            return None

        d = row_to_dict(row)
        return self._row_to_memory(d)

    async def update_memory(self, memory_id: str, **fields: Any) -> bool:
        allowed = {"content", "memory_type", "metadata_json"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            async with self._tx() as conn:
                cursor = await conn.execute(
                    "UPDATE memory_entries SET updated_at = ? WHERE id = ?",
                    (_utcnow(), memory_id),
                )
                return cursor.rowcount > 0
        if "metadata_json" in updates:
            updates["metadata_json"] = _json_dumps(updates["metadata_json"])
        updates["updated_at"] = _utcnow()
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [memory_id]
        async with self._tx() as conn:
            cursor =await conn.execute(
                f"UPDATE memory_entries SET {set_clause} WHERE id = ?", values
            )
            return cursor.rowcount > 0

    async def delete_memory(self, memory_id: str) -> bool:
        async with self._tx() as conn:
            cursor = await conn.execute(
                "DELETE FROM memory_entries WHERE id = ?", (memory_id,)
            )
            return cursor.rowcount > 0

    async def list_memories_by_status(
        self, status: str, memory_type: str | None = None,
    ) -> list[MemoryDTO]:
        conn = await self._get_conn()
        if memory_type:
            result = await conn.execute(
                "SELECT * FROM memory_entries WHERE memory_type = ? AND status = ? "
                "ORDER BY created_at DESC",
                (memory_type, status),
            )
            rows = await result.fetchall()
        else:
            result = await conn.execute(
                "SELECT * FROM memory_entries WHERE status = ? "
                "ORDER BY created_at DESC",
                (status,),
            )
            rows = await result.fetchall()
        return [self._row_to_memory(r) for r in map(row_to_dict,rows)]

    async def list_memories_by_vector_sync_status(
        self, vector_sync_status: str, memory_type: str | None = None,
    ) -> list[MemoryDTO]:
        conn = await self._get_conn()
        if memory_type:
            result = await conn.execute(
                "SELECT * FROM memory_entries WHERE memory_type = ? AND vector_sync_status = ? "
                "ORDER BY created_at DESC",
                (memory_type, vector_sync_status,),
            )
            rows = await result.fetchall()
        else:
            result = await conn.execute(
                "SELECT * FROM memory_entries WHERE vector_sync_status = ? "
                "ORDER BY created_at DESC",
                (vector_sync_status,),
            )
            rows = await result.fetchall()
        return [self._row_to_memory(r) for r in map(row_to_dict,rows)]

    async def update_vector_sync_status(
            self,
            memory_id: str,
            vector_sync_status: str,
    ) -> bool:
        allowed_statuses = {"pending", "synced", "failed"}
        if vector_sync_status not in allowed_statuses:
            raise ValueError(
                f"Unsupported vector_sync_status: {vector_sync_status}"
            )

        async with self._tx() as conn:
            cursor = await conn.execute(
                "UPDATE memory_entries "
                "SET vector_sync_status = ?, updated_at = ? "
                "WHERE id = ?",
                (
                    vector_sync_status,
                    _utcnow(),
                    memory_id,
                ),)
            return cursor.rowcount > 0

    async def list_memories_for_vector_retry(self) -> list[MemoryDTO]:
        conn = await self._get_conn()
        result = await conn.execute(
            "SELECT * FROM memory_entries "
            "WHERE status = ? "
            "AND vector_sync_status IN (?, ?) "
            "ORDER BY created_at ASC",
            ("active", "pending", "failed"),
        )
        rows = await result.fetchall()

        return [
            self._row_to_memory(row)
            for row in map(row_to_dict, rows)
        ]

    async def search_by_text(self, keyword: str, limit: int = 20) -> list[MemoryDTO]:
        conn = await self._get_conn()
        result = await conn.execute(
            "SELECT * FROM memory_entries WHERE content LIKE ? "
            "ORDER BY created_at DESC LIMIT ?",
            (f"%{keyword}%", limit),
        )
        rows = await result.fetchall()
        return [self._row_to_memory(r) for r in map(row_to_dict,rows)]

    async def list_all_memories(self) -> list[MemoryDTO]:
        return await self.list_memories_by_status(status="active")

    @staticmethod
    def _row_to_memory(row: dict) -> MemoryDTO:
        return MemoryDTO(
            id=row["id"], conversation_id=row["conversation_id"],
            content=row["content"],memory_type=row["memory_type"],
            metadata=_json_loads(row.get("metadata_json")),
            created_at=row.get("created_at"), updated_at=row.get("updated_at"),
            extra={
                "status":row.get("status"),
                "vector_sync_status":row.get("vector_sync_status"),
            }
        )

    async def list_recent_messages(
        self, conversation_id: str, limit: int = 12
    ) -> list[MemoryDTO]:
        conn = await self._get_conn()
        result = await conn.execute(
            "SELECT id, conversation_id, role, content, created_at "
            "FROM messages WHERE conversation_id = ? ORDER BY created_at DESC LIMIT ?",
            (conversation_id, limit),
        )
        rows = await result.fetchall()

        result = [
            MemoryDTO(
                id=row["id"],
                conversation_id=row["conversation_id"],
                content=row["content"],
                memory_type=row["role"],
                created_at=row["created_at"],
            )
            for row in map(row_to_dict,rows)
        ]
        result.reverse()
        return result
