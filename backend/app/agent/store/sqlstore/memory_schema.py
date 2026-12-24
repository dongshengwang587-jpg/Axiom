"""记忆存储的兼容迁移及事务内索引任务创建。"""

from __future__ import annotations

from uuid import uuid4

import aiosqlite

from app.agent.store.sqlstore.base import MEMORY_SCHEMA, _utcnow

DECISION_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_decision_events (
    event_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'applied', 'rejected', 'failed')),
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    next_retry_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    applied_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mem_events_due
    ON memory_decision_events(status, next_retry_at);
CREATE TABLE IF NOT EXISTS memory_index_jobs (
    job_id TEXT PRIMARY KEY,
    event_id TEXT,
    memory_id TEXT NOT NULL,
    memory_revision INTEGER NOT NULL,
    index_type TEXT NOT NULL CHECK(index_type IN ('vector', 'bm25')),
    operation TEXT NOT NULL CHECK(operation IN ('upsert', 'remove')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'done', 'failed')),
    attempt_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT NOT NULL,
    last_error TEXT,
    UNIQUE(memory_id, memory_revision, index_type)
);
CREATE INDEX IF NOT EXISTS idx_mem_jobs_due
    ON memory_index_jobs(status, next_retry_at);
"""


async def schedule_indexes(
    conn: aiosqlite.Connection, memory_id: str, revision: int,
    operation: str, event_id: str | None = None,
) -> None:
    for index_type in ("bm25", "vector"):
        await conn.execute(
            "INSERT OR IGNORE INTO memory_index_jobs "
            "(job_id, event_id, memory_id, memory_revision, index_type, operation, next_retry_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (uuid4().hex, event_id, memory_id, revision, index_type, operation, _utcnow()),
        )


async def migrate_memory_schema(conn: aiosqlite.Connection) -> None:
    # executescript 有隐式提交行为，因此在显式迁移事务之前执行。
    await conn.executescript(MEMORY_SCHEMA + DECISION_SCHEMA)
    try:
        await conn.execute("BEGIN IMMEDIATE")
        for table, additions in (
            ("memory_entries", {
                "revision": "INTEGER NOT NULL DEFAULT 1",
                "last_mentioned_at": "TEXT",
                "superseded_by": "TEXT",
            }),
            ("memory_vectors", {"memory_revision": "INTEGER NOT NULL DEFAULT 1"}),
        ):
            async with conn.execute(f"PRAGMA table_info({table})") as cursor:
                existing = {row[1] for row in await cursor.fetchall()}
            for column, definition in additions.items():
                if column not in existing:
                    await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        # 补齐旧数据尚未同步的任务；唯一约束确保重复启动不会重复创建。
        async with conn.execute(
            "SELECT m.id, m.revision, m.status, v.memory_id IS NULL AS missing_vector "
            "FROM memory_entries AS m LEFT JOIN memory_vectors AS v "
            "ON v.memory_id = m.id AND v.memory_revision = m.revision "
            "AND v.conversation_id = m.conversation_id "
            "WHERE m.vector_sync_status != 'synced' OR m.status != 'active' "
            "OR v.memory_id IS NULL"
        ) as cursor:
            rows = await cursor.fetchall()
        for row in rows:
            await schedule_indexes(conn, row[0], row[1],
                                   "upsert" if row[2] == "active" else "remove")
            if row[2] == "active" and row[3]:
                await conn.execute(
                    "UPDATE memory_entries SET vector_sync_status = 'pending' "
                    "WHERE id = ? AND vector_sync_status = 'synced'", (row[0],),
                )
                # 已标记完成但索引丢失的任务可以重新执行；保留耗尽重试的 failed 状态。
                await conn.execute(
                    "UPDATE memory_index_jobs SET status = 'pending', attempt_count = 0, "
                    "next_retry_at = ?, last_error = NULL WHERE memory_id = ? "
                    "AND memory_revision = ? AND index_type = 'vector' AND status = 'done'",
                    (_utcnow(), row[0], row[1]),
                )
        await conn.commit()
    except BaseException:
        await conn.rollback()
        raise
