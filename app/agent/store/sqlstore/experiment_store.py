"""实验领域存储：experiments + training_events。"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import aiosqlite

from app.agent.domain.dto import ExperimentDTO
from app.agent.store.sqlstore.base import _JsonStore, _json_dumps, _json_loads, _new_id, _utcnow, EXPERIMENTS_SCHEMA, \
    row_to_dict


class ExperimentStore(_JsonStore):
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
            await conn.executescript(EXPERIMENTS_SCHEMA)

    async def drop_db(self) -> None:
        async with self._tx() as conn:
            await conn.executescript("""DROP TABLE IF EXISTS training_events; DROP TABLE IF EXISTS experiments;""")

    async def create_experiment(
        self,
        name: str,
        config: dict[str, Any] | None = None,
        status: str = "created",
    ) -> ExperimentDTO | None:
        eid = _new_id()
        now = _utcnow()
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO experiments (id, name, status, "
                "config_json, started_at, ended_at, created_at) "
                "VALUES (?, ?, ?, ?, NULL, NULL, ?)",
                (eid, name, status, _json_dumps(config or {}), now),
            )
        return await self.get_experiment(eid)

    async def get_experiment(self, experiment_id: str) -> ExperimentDTO | None:
        conn = await self._get_conn()
        result= await conn.execute(
            "SELECT * FROM experiments WHERE id = ?", (experiment_id,)
        )
        row = await result.fetchone()
        if row is None:
            return None

        d = row_to_dict(row)
        return ExperimentDTO(
            id=d.get("id"), name=d.get("name"), status=d.get("status"),
            config=_json_loads(d.get("config_json")),
            started_at=d.get("started_at"), ended_at=d.get("ended_at"),
            created_at=d.get("created_at"),
        )

    async def list_experiments(
        self, status: str | None = None, limit: int = 20
    ) -> list[ExperimentDTO]:
        conn = await self._get_conn()
        if status:
            result = await conn.execute(
                "SELECT * FROM experiments WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            )
            rows = await result.fetchall()
        else:
            result = await conn.execute(
                "SELECT * FROM experiments ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
            rows = await result.fetchall()

        return [
        ExperimentDTO(
                id=d.get("id"), name=d.get("name"), status=d.get("status"),
                config=_json_loads(d.get("config_json")),
                started_at=d.get("started_at"), ended_at=d.get("ended_at"),
                created_at=d.get("created_at"),
            )
            for d in map(row_to_dict, rows)
        ]

    async def update_experiment_status(self, experiment_id: str, status: str) -> bool:
        async with self._tx() as conn:
            cursor = await conn.execute(
                "UPDATE experiments SET status = ? WHERE id = ?", (status, experiment_id)
            )
            return cursor.rowcount > 0

    async def add_event(
        self,
        experiment_id: str,
        event_type: str,
        event_data: dict[str, Any] | None = None,
    ) -> str:
        eid = _new_id()
        now = _utcnow()
        async with self._tx() as conn:
            await conn.execute(
                "INSERT INTO training_events (id, experiment_id, event_type, event_data, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (eid, experiment_id, event_type, _json_dumps(event_data or {}), now),
            )
        return eid
