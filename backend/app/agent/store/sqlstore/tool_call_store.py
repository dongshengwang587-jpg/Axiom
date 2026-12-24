"""工具调用快照；同一调用的状态更新覆盖同一行。"""
import asyncio
import json
from contextlib import asynccontextmanager

from app.agent.store.sqlstore.base import _JsonStore


class ToolCallStore(_JsonStore):
    def __init__(self, db_path: str):
        super().__init__(db_path)
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def _tx(self):
        async with self._lock:
            conn = await self._get_conn()
            try:
                yield conn
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise

    async def init_db(self) -> None:
        async with self._tx() as conn:
            await conn.executescript("""
                CREATE TABLE IF NOT EXISTS tool_call_records (
                    id TEXT PRIMARY KEY, channel TEXT NOT NULL,
                    conversation_id TEXT NOT NULL, created_at TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tool_call_conversation
                ON tool_call_records(channel, conversation_id, created_at);
            """)

    async def save(self, record: dict) -> None:
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO tool_call_records VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                (record["id"], record["channel"], record["conversation_id"], record["created_at"],
                 json.dumps(record, ensure_ascii=False)),
            )

    async def list_calls(self, channel: str, conversation_id: str, limit: int = 500) -> list[dict]:
        async with self._tx() as conn:
            async with conn.execute(
                "SELECT data FROM tool_call_records WHERE channel=? AND conversation_id=? "
                "ORDER BY created_at DESC LIMIT ?", (channel, conversation_id, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return [json.loads(row[0]) for row in reversed(rows)]
