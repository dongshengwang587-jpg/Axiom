from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import aiosqlite

from app.agent.store.sqlstore.base import _JsonStore, WORKSPACE_SCHEMA, _new_id, _utcnow, row_to_dict, CONVERSATIONS_SCHEMA
from app.agent.domain.dto import WorkSpaceQuery


class WorkspaceStore(_JsonStore):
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
            await conn.executescript(WORKSPACE_SCHEMA)
    async def drop_db(self) -> None:
        async with self._tx() as conn:
            await conn.executescript("""DROP TABLE IF EXISTS workspaces;""")

    async def create_workspace(self, conversation_id:str, storage_path:str) -> None:
        eid = _new_id()
        now = _utcnow()
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO workspaces "
                "(id, conversation_id, file_path, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (eid, conversation_id, str(storage_path), now, now),
            )

    async def delete_workspace(self, conversation_id:str) -> None:
        async with self._tx() as conn:
            await conn.execute(
                "DELETE FROM workspaces WHERE conversation_id = ?",
                (conversation_id,),
            )

    async def query_workspaces(
            self, conversation_id: str | None
    ) -> list[WorkSpaceQuery] | WorkSpaceQuery | None:
        conn = await self._get_conn()

        if conversation_id:
            result = await conn.execute(
                "SELECT * FROM workspaces WHERE conversation_id = ?",
                (conversation_id,),
            )
            row_s = await result.fetchone()
            if row_to_dict(row_s) is not None:
                return self.row_to_query(row_to_dict(row_s))
            else:
                return None
        else:
            result = await conn.execute("SELECT * FROM workspaces")
        row_s = await result.fetchall()
        if not row_s:
            return None
        return [self.row_to_query(row_to_dict(row)) for row in row_s]



    @staticmethod
    def row_to_query(row: dict[str,str]) -> WorkSpaceQuery:
        return WorkSpaceQuery(
            id=row["id"],
            conversation_id=row["conversation_id"],
            file_path=row["file_path"],
            created_at=row["created_at"],
            updated_at=row["updated_at"]
        )


