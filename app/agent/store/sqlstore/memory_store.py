"""记忆领域存储：memory_entries。"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncGenerator

import aiosqlite

from app.agent.domain.dto import MemoryDTO
from app.agent.domain.memory_decision import MemoryApplyResult, MemoryDecisionEvent, MemoryIndexJob
from app.agent.store.sqlstore.memory_schema import migrate_memory_schema, schedule_indexes
from app.agent.store.sqlstore.base import _JsonStore, _json_dumps, _json_loads, _utcnow, row_to_dict

logger = logging.getLogger(__name__)

class MemoryStore(_JsonStore):
    def __init__(self, db_path: str) -> None:
        super().__init__(db_path)
        self.lock = asyncio.Lock()

    @asynccontextmanager
    async def _tx(self) -> AsyncGenerator[aiosqlite.Connection, None]:
        async with self.lock:
            conn = await self._get_conn()
            try:
                await conn.execute("BEGIN IMMEDIATE")
                yield conn
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise

    async def init_db(self) -> None:
        async with self.lock:
            await migrate_memory_schema(await self._get_conn())

    async def drop_db(self) -> None:
        async with self._tx() as conn:
            await conn.executescript(
                "DROP TABLE IF EXISTS memory_index_jobs; DROP TABLE IF EXISTS memory_decision_events;"
                "DROP TABLE IF EXISTS memory_vectors; DROP TABLE IF EXISTS memory_entries;"
            )

    async def add_memory(
        self,
        conversation_id: str,
        memory_content: str,
        *,
        memory_type: str,
        metadata: dict[str, Any] | None = None,
        memory_id: str,
    ) -> str:
        now = _utcnow()
        meta = _json_dumps(metadata or {})
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO memory_entries (id, conversation_id, content, memory_type, "
                "metadata_json, status, vector_sync_status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (memory_id, conversation_id, memory_content, memory_type, meta, "active","pending", now, now),
            )
            await schedule_indexes(conn, memory_id, 1, "upsert")
        return memory_id

    async def get_memory(self, memory_id: str) -> MemoryDTO | None:
        async with self._read() as conn:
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
                    "UPDATE memory_entries SET last_mentioned_at = ? WHERE id = ? AND status = 'active'",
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
                f"UPDATE memory_entries SET {set_clause}, revision = revision + 1, "
                "vector_sync_status = 'pending' WHERE id = ? AND status = 'active'", values
            )
            if cursor.rowcount:
                row = await self._read_row(conn, memory_id)
                await schedule_indexes(conn, memory_id, row["revision"], "upsert")
            return cursor.rowcount > 0

    async def delete_memory(self, memory_id: str) -> bool:
        async with self._tx() as conn:
            row = await self._read_row(conn, memory_id)
            if row is not None:
                await schedule_indexes(conn, memory_id, row["revision"] + 1, "remove")
            cursor = await conn.execute(
                "DELETE FROM memory_entries WHERE id = ?", (memory_id,)
            )
            return cursor.rowcount > 0

    async def list_memories_by_status(
        self, status: str, memory_type: str | None = None,
    ) -> list[MemoryDTO]:
        async with self._read() as conn:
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
        async with self._read() as conn:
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
            *, expected_revision: int | None = None,
    ) -> bool:
        allowed_statuses = {"pending", "synced", "failed"}
        if vector_sync_status not in allowed_statuses:
            raise ValueError(
                f"Unsupported vector_sync_status: {vector_sync_status}"
            )

        async with self._tx() as conn:
            cursor = await conn.execute(
                "UPDATE memory_entries "
                "SET vector_sync_status = ? "
                "WHERE id = ? AND status = 'active' AND (? IS NULL OR revision = ?)",
                (
                    vector_sync_status,
                    memory_id,
                    expected_revision, expected_revision,
                ),)
            return cursor.rowcount > 0

    async def list_memories_for_vector_retry(self) -> list[MemoryDTO]:
        async with self._read() as conn:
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
        async with self._read() as conn:
            result = await conn.execute(
                "SELECT * FROM memory_entries WHERE content LIKE ? AND status = 'active' "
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
            revision=row.get("revision", 1), last_mentioned_at=row.get("last_mentioned_at"),
            extra={
                "status":row.get("status"),
                "vector_sync_status":row.get("vector_sync_status"),
                "superseded_by": row.get("superseded_by"),
            }
        )

    async def list_recent_messages(
        self, conversation_id: str, limit: int = 12
    ) -> list[MemoryDTO]:
        async with self._read() as conn:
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

    @asynccontextmanager
    async def _read(self) -> AsyncGenerator[aiosqlite.Connection, None]:
        async with self.lock:
            yield await self._get_conn()

    async def close(self) -> None:
        async with self.lock:
            await super().close()

    @staticmethod
    async def _read_row(conn: aiosqlite.Connection, memory_id: str) -> aiosqlite.Row | None:
        async with conn.execute("SELECT * FROM memory_entries WHERE id = ?", (memory_id,)) as cursor:
            return await cursor.fetchone()

    @staticmethod
    async def _persist_event(conn: aiosqlite.Connection, event: MemoryDecisionEvent) -> aiosqlite.Row:
        await conn.execute(
            "INSERT OR IGNORE INTO memory_decision_events "
            "(event_id, conversation_id, payload_json, payload_hash, next_retry_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (event.event_id, event.conversation_id, event.to_json(), event.payload_hash,
             _utcnow(), event.created_at),
        )
        async with conn.execute(
            "SELECT * FROM memory_decision_events WHERE event_id = ?", (event.event_id,)
        ) as cursor:
            row = await cursor.fetchone()
        if row["payload_hash"] != event.payload_hash:
            raise ValueError("同一 event_id 的决策内容不能改变")
        return row

    async def save_decision_event(self, event: MemoryDecisionEvent) -> None:
        event.validate()
        async with self._tx() as conn:
            await self._persist_event(conn, event)

    async def list_pending_decisions(self, limit: int = 100) -> list[MemoryDecisionEvent]:
        async with self._read() as conn:
            async with conn.execute(
                "SELECT event_id, conversation_id, payload_json, payload_hash "
                "FROM memory_decision_events WHERE status = 'pending' "
                "AND next_retry_at <= ? ORDER BY created_at, event_id LIMIT ?", (_utcnow(), limit),
            ) as cursor:
                rows = await cursor.fetchall()
        events = []
        for row in rows:
            try:
                event = MemoryDecisionEvent.from_json(row["payload_json"])
                if (event.event_id != row["event_id"]
                        or event.conversation_id != row["conversation_id"]
                        or event.payload_hash != row["payload_hash"]):
                    raise ValueError("事件内容与持久化标识或校验值不一致")
            except (ValueError, TypeError, KeyError) as exc:
                # 一条损坏事件不能阻塞整批正常事件的恢复。
                await self.fail_decision_event(row["event_id"], str(exc), retryable=False)
                logger.error("Invalid persisted memory event: id=%s error=%s", row["event_id"], exc)
                continue
            events.append(event)
        return events

    async def fail_decision_event(
        self, event_id: str, error: str, *, retryable: bool, max_attempts: int = 5,
    ) -> None:
        async with self._tx() as conn:
            async with conn.execute(
                "SELECT attempt_count FROM memory_decision_events WHERE event_id = ? AND status = 'pending'",
                (event_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return
            attempts = row[0] + 1
            retry_at = (datetime.now(timezone.utc) + timedelta(seconds=min(2 ** attempts, 60))).isoformat()
            await conn.execute(
                "UPDATE memory_decision_events SET status = ?, attempt_count = ?, "
                "last_error = ?, next_retry_at = ? WHERE event_id = ?",
                ("pending" if retryable and attempts < max_attempts else "failed",
                 attempts, error[:2000], retry_at, event_id),
            )

    async def apply_decision(self, event: MemoryDecisionEvent) -> MemoryApplyResult:
        event.validate()
        async with self._tx() as conn:
            saved = await self._persist_event(conn, event)
            if saved["status"] == "applied":
                return MemoryApplyResult("already_applied", event.event_id, event.new_memory_id)
            if saved["status"] in ("rejected", "failed"):
                return MemoryApplyResult("rejected", event.event_id, reason=saved["last_error"] or "")
            reason = ""
            for snapshot in event.candidate_snapshots:
                row = await self._read_row(conn, snapshot.memory_id)
                if (row is None or row["conversation_id"] != event.conversation_id
                        or row["status"] != "active" or row["revision"] != snapshot.revision
                        or row["content"] != snapshot.content or row["memory_type"] != snapshot.memory_type):
                    reason = f"候选记忆不存在、已变化或不属于本会话：{snapshot.memory_id}"
                    break
            if event.new_memory_id and await self._read_row(conn, event.new_memory_id) is not None:
                reason = "新增记忆 ID 已被占用"
            if reason:
                await conn.execute(
                    "UPDATE memory_decision_events SET status = 'rejected', last_error = ? WHERE event_id = ?",
                    (reason, event.event_id),
                )
                return MemoryApplyResult("rejected", event.event_id, reason=reason)
            now = _utcnow()
            if event.new_memory_id is not None:
                await conn.execute(
                    "INSERT INTO memory_entries "
                    "(id, conversation_id, content, memory_type, metadata_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (event.new_memory_id, event.conversation_id, event.memory_content, event.memory_type,
                     _json_dumps({"decision_event_id": event.event_id}), now, now),
                )
                await schedule_indexes(conn, event.new_memory_id, 1, "upsert", event.event_id)
            for memory_id in event.same_ids:
                await conn.execute(
                    "UPDATE memory_entries SET last_mentioned_at = "
                    "CASE WHEN last_mentioned_at IS NULL OR julianday(last_mentioned_at) < julianday(?) "
                    "THEN ? ELSE last_mentioned_at END WHERE id = ?",
                    (event.created_at, event.created_at, memory_id),
                )
            for memory_id in event.conflict_ids:
                await conn.execute(
                    "UPDATE memory_entries SET status = ?, superseded_by = ?, revision = revision + 1, "
                    "updated_at = ? WHERE id = ?",
                    ("superseded" if event.new_memory_id else "deleted", event.new_memory_id, now, memory_id),
                )
                row = await self._read_row(conn, memory_id)
                await schedule_indexes(conn, memory_id, row["revision"], "remove", event.event_id)
            await conn.execute(
                "UPDATE memory_decision_events SET status = 'applied', applied_at = ?, last_error = NULL "
                "WHERE event_id = ?", (now, event.event_id),
            )
            return MemoryApplyResult("applied", event.event_id, event.new_memory_id)

    async def list_pending_index_jobs(self, limit: int = 100) -> list[MemoryIndexJob]:
        async with self._read() as conn:
            async with conn.execute(
                "SELECT job_id, memory_id, memory_revision, index_type, operation, attempt_count "
                "FROM memory_index_jobs WHERE status = 'pending' AND next_retry_at <= ? "
                "ORDER BY next_retry_at, job_id LIMIT ?", (_utcnow(), limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return [MemoryIndexJob(**dict(r)) for r in rows]

    async def finish_index_job(self, job_id: str) -> None:
        async with self._tx() as conn:
            await conn.execute(
                "UPDATE memory_index_jobs SET status = 'done', last_error = NULL WHERE job_id = ?", (job_id,),
            )

    async def fail_index_job(
        self, job_id: str, error: str, *, max_attempts: int = 8,
        retry_delay: float | None = None,
    ) -> None:
        async with self._tx() as conn:
            async with conn.execute(
                "SELECT attempt_count FROM memory_index_jobs WHERE job_id = ? AND status = 'pending'", (job_id,)
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return
            attempts = row[0] + 1
            delay = min(2 ** attempts, 300) if retry_delay is None else retry_delay
            retry_at = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            await conn.execute(
                "UPDATE memory_index_jobs SET status = ?, attempt_count = ?, next_retry_at = ?, "
                "last_error = ? WHERE job_id = ?",
                ("failed" if attempts >= max_attempts else "pending", attempts, retry_at, error[:2000], job_id),
            )
