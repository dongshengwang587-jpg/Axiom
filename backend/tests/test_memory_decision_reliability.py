"""故障注入测试：严格协议、持久化恢复、迁移和异步取消；不调用外部服务。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.agent.bootstrap.app import AppRuntime
from app.agent.bus.cache_bus import CacheBus
from app.agent.domain.memory_decision import MemoryCandidateSnapshot, MemoryDecisionEvent
from app.agent.looping.memory_decision import MemoryDecisionHandler
from app.agent.memory.memory import MemoryService
from app.agent.memory.retry import MemoryRetryService
from app.agent.store.sqlstore.base import MEMORY_SCHEMA
from app.agent.store.sqlstore.memory_store import MemoryStore
from app.agent.store.vectorstore.sqlite_store import SqliteVectorStore


def event(event_id: str = "event-1") -> MemoryDecisionEvent:
    return MemoryDecisionEvent(
        event_id=event_id, conversation_id="conversation-1",
        new_memory_id=f"memory-{event_id}", memory_content="使用 ResNet18 做基线",
        memory_type="experiment_fact", same_ids=(), conflict_ids=(),
        candidate_snapshots=(), reason="用户确认基线", created_at=datetime.now(timezone.utc).isoformat(),
    )


@pytest.mark.parametrize("payload", [
    {"reason": "缺少 memory", "candidate_decisions": []},
    {"reason": "多余字段", "memory": None, "candidate_decisions": [], "extra": True},
    {"reason": "空类别字段也不允许", "memory": None, "memory_type": None,
     "candidate_decisions": []},
    {"reason": "NaN", "memory": float("nan"), "candidate_decisions": []},
    {"reason": "多余候选字段", "memory": None,
     "candidate_decisions": [{"id": "m1", "action": "Same", "delete": True}]},
    {"reason": "action 类型错误", "memory": None,
     "candidate_decisions": [{"id": "m1", "action": []}]},
])
def test_model_output_must_match_entire_protocol(payload: dict) -> None:
    with pytest.raises(ValueError):
        MemoryDecisionHandler._parse_decision_event(
            raw_content=json.dumps(payload), conversation_id="conversation-1",
            snapshots=[MemoryCandidateSnapshot("m1", "old", "experiment_fact", 1)],
        )


def test_no_invented_empty_candidates_when_retrieval_fails() -> None:
    async def run() -> None:
        provider = SimpleNamespace(chat=AsyncMock())
        service = MemoryService(
            vector_store=SimpleNamespace(similarity_search=AsyncMock()),
            memory_repo=SimpleNamespace(list_recent_messages=AsyncMock(return_value=[])),
            embedding=SimpleNamespace(embed=AsyncMock(side_effect=RuntimeError("offline"))),
        )
        handler = MemoryDecisionHandler(provider, service)
        enqueue = AsyncMock()
        with pytest.raises(RuntimeError, match="检索来源"):
            await handler.decide_and_apply(
                user_message="再次使用 ResNet18", assistant_response="好的",
                conversation_id="conversation-1", enqueue_cache=enqueue,
            )
        provider.chat.assert_not_awaited()
        enqueue.assert_not_awaited()
        # 面向普通问答的原有降级行为不变。
        assert await service.retrieve("ResNet18") == []
    asyncio.run(run())


def test_persistence_required_and_event_is_immutable() -> None:
    async def run() -> None:
        bus = CacheBus()
        with pytest.raises(RuntimeError, match="persistence"):
            await bus.enqueue(event())
        with pytest.raises(ValueError, match="tuple"):
            replace(event(), same_ids=[]).validate()
        saved = AsyncMock()
        bus = CacheBus(save_event=saved)
        bus.stop()
        with pytest.raises(RuntimeError, match="stopped"):
            await bus.enqueue(event())
        saved.assert_not_awaited()
    asyncio.run(run())


def test_bad_persisted_event_does_not_block_good_events(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoryStore(str(tmp_path / "events.db"))
        await repo.init_db()
        try:
            bad, good = event("bad"), event("good")
            await repo.save_decision_event(bad)
            await repo.save_decision_event(good)
            async with repo._tx() as conn:
                await conn.execute(
                    "UPDATE memory_decision_events SET payload_json = '{' WHERE event_id = ?",
                    (bad.event_id,),
                )
            assert await repo.list_pending_decisions() == [good]
            assert (await repo.apply_decision(good)).status == "applied"
            async with repo._read() as conn:
                cursor = await conn.execute(
                    "SELECT status FROM memory_decision_events WHERE event_id = ?", (bad.event_id,),
                )
                assert (await cursor.fetchone())[0] == "failed"
        finally:
            await repo.close()
    asyncio.run(run())


@pytest.mark.parametrize("error,retryable", [
    (sqlite3.OperationalError("database is locked"), True),
    (sqlite3.OperationalError("no such table: memory_entries"), False),
    (sqlite3.IntegrityError("constraint failed"), False),
    (ValueError("bad candidate"), False),
])
def test_bus_only_retries_transient_storage_errors(error: Exception, retryable: bool) -> None:
    async def run() -> None:
        fail = AsyncMock()
        bus = CacheBus(save_event=AsyncMock(), list_pending_events=AsyncMock(return_value=[]),
                       fail_event=fail)
        bus.set_handler(AsyncMock(side_effect=error))
        await bus.enqueue(event())
        worker = asyncio.create_task(bus.run_forever())
        try:
            assert await bus.drain(timeout=2)
            fail.assert_awaited_once_with("event-1", str(error), retryable=retryable)
        finally:
            bus.stop()
            await asyncio.wait_for(worker, 2)
    asyncio.run(run())


def test_cancelled_transaction_rolls_back_and_event_can_replay(tmp_path: Path, monkeypatch) -> None:
    async def run() -> None:
        from app.agent.store.sqlstore import memory_store as module

        repo = MemoryStore(str(tmp_path / "cancel.db"))
        await repo.init_db()
        entered = asyncio.Event()
        original = module.schedule_indexes

        async def pause_after_insert(*args, **kwargs) -> None:
            entered.set()
            await asyncio.Event().wait()

        task = None
        try:
            ev = event()
            await repo.save_decision_event(ev)
            monkeypatch.setattr(module, "schedule_indexes", pause_after_insert)
            task = asyncio.create_task(repo.apply_decision(ev))
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert await repo.get_memory(ev.new_memory_id) is None
            assert await repo.list_pending_decisions() == [ev]
            assert await repo.list_pending_index_jobs() == []
            monkeypatch.setattr(module, "schedule_indexes", original)
            assert (await repo.apply_decision(ev)).status == "applied"
            assert len(await repo.list_pending_index_jobs()) == 2
        finally:
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await repo.close()
    asyncio.run(run())


def test_cancelled_bus_preserves_pending_event_and_queue_accounting(tmp_path: Path) -> None:
    async def run() -> None:
        repo = MemoryStore(str(tmp_path / "cancel_bus.db"))
        await repo.init_db()
        entered = asyncio.Event()

        async def wait_handler(_event) -> None:
            entered.set()
            await asyncio.Event().wait()

        bus = CacheBus(save_event=repo.save_decision_event,
                       list_pending_events=repo.list_pending_decisions,
                       fail_event=repo.fail_decision_event)
        bus.set_handler(wait_handler)
        task = None
        try:
            await bus.enqueue(event())
            task = asyncio.create_task(bus.run_forever())
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert await bus.drain(timeout=0.1)
            assert len(await repo.list_pending_decisions()) == 1
        finally:
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            await repo.close()
    asyncio.run(run())


def test_existing_database_migration_and_missing_index_recovery(tmp_path: Path) -> None:
    db = tmp_path / "legacy.db"
    legacy_schema = MEMORY_SCHEMA
    for column in (
        "    revision INTEGER NOT NULL DEFAULT 1,\n", "    last_mentioned_at TEXT,\n",
        "    superseded_by TEXT,\n", "    memory_revision INTEGER NOT NULL DEFAULT 1,\n",
    ):
        legacy_schema = legacy_schema.replace(column, "")
    with sqlite3.connect(db) as conn:
        conn.executescript(legacy_schema)
        conn.execute(
            "INSERT INTO memory_entries (id, conversation_id, content, memory_type, "
            "vector_sync_status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("legacy", "conversation-1", "existing data", "fact", "synced", "old", "old"),
        )

    async def run() -> None:
        repo, vectors = MemoryStore(str(db)), SqliteVectorStore(str(db), dimension=2)
        try:
            await repo.init_db()
            await vectors.init_store()
            await repo.init_db()
            memory = await repo.get_memory("legacy")
            assert memory.content == "existing data" and memory.revision == 1
            assert memory.extra["vector_sync_status"] == "pending"
            assert len(await repo.list_pending_index_jobs()) == 2
            retry = MemoryRetryService(
                memory_repo=repo, vector_store=vectors,
                embedding=SimpleNamespace(embed=AsyncMock(return_value=[1.0, 0.0])),
            )
            assert (await retry.process_pending_index_jobs()).synced == 2
            assert await vectors.delete_embeddings(["legacy"])
            # 已完成的向量任务也能在索引丢失后恢复，而不复制记忆。
            await repo.init_db()
            jobs = await repo.list_pending_index_jobs()
            assert len(jobs) == 1 and jobs[0].index_type == "vector"
            assert (await retry.process_pending_index_jobs()).synced == 1
            assert len(await repo.list_all_memories()) == 1
        finally:
            await vectors.close()
            await repo.close()
    asyncio.run(run())


def test_runtime_cleans_remaining_workers_after_cache_task_fails() -> None:
    async def run() -> None:
        fail_now = asyncio.Event()
        sync_stop = asyncio.Event()

        async def cache_worker() -> None:
            await fail_now.wait()
            raise RuntimeError("cache shutdown failure")

        async def sync_worker() -> None:
            await sync_stop.wait()

        cache = SimpleNamespace(stop=fail_now.set)
        sync = SimpleNamespace(stop=sync_stop.set)
        approvals = SimpleNamespace(close=AsyncMock())
        runtime = AppRuntime(
            conversation_service=Mock(), bus=Mock(), cache_bus=cache,
            agent_consume_loop=Mock(), memory_sync_worker=sync, approval_service=approvals,
        )
        tasks = [asyncio.create_task(cache_worker(), name="cache-bus"),
                 asyncio.create_task(sync_worker(), name="memory-sync-worker")]
        runtime._tasks = tasks
        try:
            with pytest.raises(ExceptionGroup, match="closing AppRuntime"):
                await runtime.close(shutdown_timeout=0.1)
            assert runtime._closed and all(task.done() for task in tasks)
            approvals.close.assert_awaited_once()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    asyncio.run(run())
