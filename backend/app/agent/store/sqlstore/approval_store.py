"""通用工具审批持久化；与旧的实验审批表相互独立。"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from collections.abc import AsyncIterator

import aiosqlite

from app.agent.domain.approval import ToolApproval
from app.agent.store.sqlstore.base import _JsonStore


class ApprovalStore(_JsonStore):
    def __init__(self, db_path: str) -> None:
        super().__init__(db_path)
        self._lock = asyncio.Lock()

    @asynccontextmanager
    async def _tx(self) -> AsyncIterator[aiosqlite.Connection]:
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
                CREATE TABLE IF NOT EXISTS tool_approvals (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    tool_call_id TEXT NOT NULL,
                    data TEXT NOT NULL,
                    UNIQUE(owner_id, run_id, tool_call_id)
                );
                CREATE INDEX IF NOT EXISTS idx_tool_approval_owner ON tool_approvals(owner_id);
            """)

    async def insert(self, approval: ToolApproval) -> None:
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO tool_approvals VALUES (?, ?, ?, ?, ?)",
                (approval.id, approval.owner_id, approval.run_id, approval.tool_call_id,
                 json.dumps(asdict(approval), ensure_ascii=False)),
            )

    async def get(self, approval_id: str) -> ToolApproval | None:
        async with self._tx() as conn:
            async with conn.execute("SELECT data FROM tool_approvals WHERE id=?", (approval_id,)) as cursor:
                row = await cursor.fetchone()
        return ToolApproval(**json.loads(row[0])) if row else None

    async def list_owned(self, owner_id: str) -> list[ToolApproval]:
        async with self._tx() as conn:
            async with conn.execute("SELECT data FROM tool_approvals WHERE owner_id=?", (owner_id,)) as cursor:
                rows = await cursor.fetchall()
        return [ToolApproval(**json.loads(row[0])) for row in rows]

    async def transition(self, before: ToolApproval, **changes: str | None) -> ToolApproval:
        """比较完整旧快照后更新，防止重复点击或并发执行重复领取。"""
        after = replace(before, **changes)
        async with self._tx() as conn:
            cursor = await conn.execute(
                "UPDATE tool_approvals SET data=? WHERE id=? AND data=?",
                (json.dumps(asdict(after), ensure_ascii=False), before.id,
                 json.dumps(asdict(before), ensure_ascii=False)),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("审批状态已被其他操作更新")
        return after
