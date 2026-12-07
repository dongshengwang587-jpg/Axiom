"""记忆决策整批事务、事件持久化恢复、版本乐观锁与索引同步离线测试。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.agent.bootstrap.app import build_app
from app.agent.bootstrap.domain import build_domain
from app.agent.bus.cache_bus import CacheBus
from app.agent.bus.events import MemoryCandidateSnapshot, MemoryDecisionEvent
from app.agent.embedding.base import EmbeddingClient
from app.agent.looping.memory_decision import MemoryDecisionHandler
from app.agent.memory.cache_handler import make_cache_handler
from app.agent.memory.memory import build_memory_service
from app.agent.memory.retry import MemoryRetryService
from app.agent.store.store_runtime import StoreRuntime
from app.agent.workers.memory_sync import MemorySyncWorker


class _StubEmbedding(EmbeddingClient):
    def __init__(self, *, fail_keywords: set[str] | None = None) -> None:
        self.fail_keywords = set(fail_keywords or ())
        self.calls: list[str] = []

    @property
    def model_name(self) -> str:
        return "stub-embed-v1"

    @property
    def dimension(self) -> int:
        return 4

    async def embed(self, text: str) -> list[float]:
        self.calls.append(text)
        for keyword in self.fail_keywords:
            if keyword in text:
                raise RuntimeError(f"embedding failed for {keyword}")
        if "batch" in text.lower() or "64" in text or "128" in text:
            return [1.0, 0.0, 0.0, 0.0]
        if "resnet" in text.lower() or "cifar" in text.lower():
            return [0.0, 1.0, 0.0, 0.0]
        if "dropout" in text.lower():
            return [0.0, 0.0, 1.0, 0.0]
        return [0.5, 0.5, 0.5, 0.5]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [await self.embed(t) for t in texts]

    async def close(self) -> None:
        return None


class _StubProvider:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)

    async def chat(self, **kwargs):
        content = self._responses.pop(0)
        return SimpleNamespace(content=content)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _make_event(
    *,
    conversation_id: str = "conv-1",
    new_memory_id: str | None = None,
    memory_content: str | None = None,
    memory_type: str | None = None,
    same_ids: tuple[str, ...] = (),
    conflict_ids: tuple[str, ...] = (),
    candidate_snapshots: tuple[MemoryCandidateSnapshot, ...] = (),
    reason: str = "unit test decision",
    event_id: str | None = None,
    created_at: str | None = None,
) -> MemoryDecisionEvent:
    return MemoryDecisionEvent(
        event_id=event_id or uuid4().hex,
        conversation_id=conversation_id,
        new_memory_id=new_memory_id,
        memory_content=memory_content,
        memory_type=memory_type,
        same_ids=same_ids,
        conflict_ids=conflict_ids,
        candidate_snapshots=candidate_snapshots,
        reason=reason,
        created_at=created_at or _now_iso(),
    )


def test_handler_empty_candidates_adds_memory_and_syncs_indexes(tmp_path: Path) -> None:
    """1. 候选为空时，能够新增记忆，并通过整批事件与索引任务同步 BM25 和向量。"""

    async def _run() -> None:
        runtime = StoreRuntime(f"{tmp_path}/", vector_dimension=4)
        await runtime.init_db()
        try:
            embedding = _StubEmbedding()
            memory_service = build_memory_service(
                memory_repo=runtime.memory,
                embedding=embedding,
                vector_store=runtime.vector_store,
                with_keyword_index=True,
            )
            await memory_service.init_service()
            retry_service = MemoryRetryService(
                memory_repo=runtime.memory,
                vector_store=runtime.vector_store,
                embedding=embedding,
                keyword_index=memory_service.keyword_index,
                initial_backoff_seconds=0.0,
            )
            provider = _StubProvider([
                json.dumps(
                    {
                        "reason": "用户明确了 CIFAR-10 ResNet18 基准实验",
                        "memory": "实验配置：CIFAR-10 使用 ResNet18",
                        "memory_type": "experiment_fact",
                        "candidate_decisions": [],
                    },
                    ensure_ascii=False,
                )
            ])
            handler = MemoryDecisionHandler(provider, memory_service)
            captured: list[MemoryDecisionEvent] = []

            async def _enqueue(ev: MemoryDecisionEvent) -> None:
                await runtime.memory.save_decision_event(ev)
                captured.append(ev)

            event = await handler.decide_and_apply(
                user_message="我在 CIFAR-10 上跑 ResNet18 baseline",
                assistant_response="好的，已了解。",
                conversation_id="conv-1",
                enqueue_cache=_enqueue,
            )
            assert event is not None
            assert len(captured) == 1
            assert event.new_memory_id is not None

            apply_result = await memory_service.apply_decision(event)
            assert apply_result.status == "applied"
            assert apply_result.new_memory_id == event.new_memory_id

            # 同步 BM25 + 向量索引
            sync_result = await retry_service.process_pending_index_jobs()
            assert sync_result.scanned == 2
            assert sync_result.synced == 2
            assert sync_result.failed == 0

            hits = await memory_service.retrieve(
                "ResNet18 CIFAR-10",
                "ResNet18 CIFAR-10",
                k=4,
                conversation_id="conv-1",
            )
            assert len(hits) == 1
            assert hits[0]["id"] == event.new_memory_id
            assert hits[0]["source"] == "vector+bm25"
            assert hits[0]["revision"] == 1
            assert hits[0]["memory_type"] == "experiment_fact"
        finally:
            await runtime.close()

    asyncio.run(_run())


def test_null_memory_still_applies_same_and_multiple_conflicts(tmp_path: Path) -> None:
    """2 & 3. memory=null 仍处理 Same 和多个 Conflict，且失效记忆不可再通过 BM25/向量召回。"""

    async def _run() -> None:
        runtime = StoreRuntime(f"{tmp_path}/", vector_dimension=4)
        await runtime.init_db()
        try:
            embedding = _StubEmbedding()
            memory_service = build_memory_service(
                memory_repo=runtime.memory,
                embedding=embedding,
                vector_store=runtime.vector_store,
                with_keyword_index=True,
            )
            await memory_service.init_service()
            retry_service = MemoryRetryService(
                memory_repo=runtime.memory,
                vector_store=runtime.vector_store,
                embedding=embedding,
                keyword_index=memory_service.keyword_index,
                initial_backoff_seconds=0.0,
            )

            # 预置 3 条活跃记忆并同步索引
            await runtime.memory.add_memory(
                "conv-1", "batch_size 64", memory_type="experiment_fact", memory_id="m-same"
            )
            await runtime.memory.add_memory(
                "conv-1", "dropout 0.5", memory_type="experiment_fact", memory_id="m-c1"
            )
            await runtime.memory.add_memory(
                "conv-1", "dropout 0.8", memory_type="experiment_fact", memory_id="m-c2"
            )
            await retry_service.process_pending_index_jobs()

            snapshots = (
                MemoryCandidateSnapshot("m-same", "batch_size 64", "experiment_fact", 1),
                MemoryCandidateSnapshot("m-c1", "dropout 0.5", "experiment_fact", 1),
                MemoryCandidateSnapshot("m-c2", "dropout 0.8", "experiment_fact", 1),
            )
            # memory=null，仅撤销两条错误 dropout 记忆并更新 m-same 提及时间
            ev = _make_event(
                conversation_id="conv-1",
                new_memory_id=None,
                memory_content=None,
                memory_type=None,
                same_ids=("m-same",),
                conflict_ids=("m-c1", "m-c2"),
                candidate_snapshots=snapshots,
                reason="撤销两条错误的 dropout 记录，确认 batch_size 64 再次提及",
            )
            result = await memory_service.apply_decision(ev)
            assert result.status == "applied"

            same_row = await runtime.memory.get_memory("m-same")
            c1_row = await runtime.memory.get_memory("m-c1")
            c2_row = await runtime.memory.get_memory("m-c2")
            assert same_row is not None and same_row.revision == 1
            assert same_row.last_mentioned_at == ev.created_at
            assert c1_row is not None and c1_row.extra["status"] == "deleted" and c1_row.revision == 2
            assert c2_row is not None and c2_row.extra["status"] == "deleted" and c2_row.revision == 2

            # 即使索引任务尚未执行，召回也不得返回已失效记忆（数据库为事实来源）
            before_sync_hits = await memory_service.retrieve(
                "dropout", "dropout", k=5, conversation_id="conv-1"
            )
            assert all(h["id"] not in {"m-c1", "m-c2"} for h in before_sync_hits)

            # 消费 remove 索引任务后，向量表和 BM25 索引也已彻底清除失效记忆，仅保留 m-same
            sync_res = await retry_service.process_pending_index_jobs()
            assert sync_res.scanned == 4  # 2 memories * (bm25 + vector)
            assert sync_res.synced == 4
            assert memory_service.keyword_index is not None
            assert memory_service.keyword_index.search("dropout", conversation_id="conv-1") == []
            vec_matches = await runtime.vector_store.similarity_search(
                [0.0, 0.0, 1.0, 0.0], k=5, conversation_id="conv-1"
            )
            assert [m.id for m in vec_matches] == ["m-same"]
        finally:
            await runtime.close()

    asyncio.run(_run())


def test_transaction_rollback_idempotency_and_rejection_guards(tmp_path: Path) -> None:
    """4, 5, 6, 7. SQL 失败整批回滚、幂等防重、非法/跨会话/过期版本拒绝、向量同步不递增 revision。"""

    async def _run() -> None:
        db_dir = f"{tmp_path}/"
        runtime = StoreRuntime(db_dir, vector_dimension=4)
        await runtime.init_db()
        try:
            embedding = _StubEmbedding()
            memory_service = build_memory_service(
                memory_repo=runtime.memory,
                embedding=embedding,
                vector_store=runtime.vector_store,
                with_keyword_index=True,
            )
            retry_service = MemoryRetryService(
                memory_repo=runtime.memory,
                vector_store=runtime.vector_store,
                embedding=embedding,
                keyword_index=memory_service.keyword_index,
                initial_backoff_seconds=0.0,
            )

            await runtime.memory.add_memory(
                "conv-1", "batch_size 64", memory_type="experiment_fact", memory_id="m1"
            )
            await runtime.memory.add_memory(
                "conv-2", "other session memory", memory_type="experiment_fact", memory_id="m-other"
            )

            # 7. 向量同步成功后 revision 仍为 1，不会误判候选快照过期
            await retry_service.process_pending_index_jobs()
            m1_after_vec = await runtime.memory.get_memory("m1")
            assert m1_after_vec is not None
            assert m1_after_vec.extra["vector_sync_status"] == "synced"
            assert m1_after_vec.revision == 1

            # 6a. 跨会话候选 ID 被拒绝
            cross_ev = _make_event(
                conversation_id="conv-1",
                conflict_ids=("m-other",),
                candidate_snapshots=(
                    MemoryCandidateSnapshot("m-other", "other session memory", "experiment_fact", 1),
                ),
            )
            cross_res = await memory_service.apply_decision(cross_ev)
            assert cross_res.status == "rejected"
            other_row = await runtime.memory.get_memory("m-other")
            assert other_row is not None and other_row.extra["status"] == "active"

            # 6b. 过期版本被拒绝
            stale_ev = _make_event(
                conversation_id="conv-1",
                conflict_ids=("m1",),
                candidate_snapshots=(
                    MemoryCandidateSnapshot("m1", "batch_size 64", "experiment_fact", 99),
                ),
            )
            stale_res = await memory_service.apply_decision(stale_ev)
            assert stale_res.status == "rejected"

            # 4. 任一步 SQL 失败，整批回滚
            rollback_ev = _make_event(
                conversation_id="conv-1",
                new_memory_id="m-new-rb",
                memory_content="batch_size 128",
                memory_type="experiment_fact",
                conflict_ids=("m1",),
                candidate_snapshots=(
                    MemoryCandidateSnapshot("m1", "batch_size 64", "experiment_fact", 1),
                ),
            )
            with patch(
                "app.agent.store.sqlstore.memory_store.schedule_indexes",
                side_effect=sqlite3.OperationalError("simulated disk error"),
            ):
                with pytest.raises(sqlite3.OperationalError):
                    await memory_service.apply_decision(rollback_ev)

            # 验证完全回滚：新记忆未写入、m1 仍 active、事件未标记 applied
            assert await runtime.memory.get_memory("m-new-rb") is None
            m1_still_active = await runtime.memory.get_memory("m1")
            assert m1_still_active is not None and m1_still_active.extra["status"] == "active"

            # 5. 同一事件正常应用 + 重复应用幂等 + 同 event_id 改内容报错
            ok_ev = _make_event(
                event_id="ev-idempotent-1",
                conversation_id="conv-1",
                new_memory_id="m-new-1",
                memory_content="batch_size 128",
                memory_type="experiment_fact",
                conflict_ids=("m1",),
                candidate_snapshots=(
                    MemoryCandidateSnapshot("m1", "batch_size 64", "experiment_fact", 1),
                ),
            )
            first = await memory_service.apply_decision(ok_ev)
            assert first.status == "applied"
            m1_superseded = await runtime.memory.get_memory("m1")
            assert m1_superseded is not None
            assert m1_superseded.extra["status"] == "superseded"
            assert m1_superseded.extra["superseded_by"] == "m-new-1"

            second = await memory_service.apply_decision(ok_ev)
            assert second.status == "already_applied"

            tampered_ev = _make_event(
                event_id="ev-idempotent-1",
                conversation_id="conv-1",
                new_memory_id="m-new-2",
                memory_content="different content",
                memory_type="experiment_fact",
                candidate_snapshots=(),
            )
            with pytest.raises(ValueError, match="同一 event_id"):
                await memory_service.apply_decision(tampered_ev)
        finally:
            await runtime.close()

    asyncio.run(_run())


def test_index_failure_recovery_and_stale_vector_guard(tmp_path: Path) -> None:
    """8. 索引失败可恢复且不重做数据库决策；过期版本向量写入不会覆盖新版本。"""

    async def _run() -> None:
        runtime = StoreRuntime(f"{tmp_path}/", vector_dimension=4)
        await runtime.init_db()
        try:
            embedding = _StubEmbedding(fail_keywords={"dropout"})
            memory_service = build_memory_service(
                memory_repo=runtime.memory,
                embedding=embedding,
                vector_store=runtime.vector_store,
                with_keyword_index=True,
            )
            retry_service = MemoryRetryService(
                memory_repo=runtime.memory,
                vector_store=runtime.vector_store,
                embedding=embedding,
                keyword_index=memory_service.keyword_index,
                initial_backoff_seconds=0.0,
            )

            ev = _make_event(
                conversation_id="conv-1",
                new_memory_id="m-drop",
                memory_content="dropout 0.3",
                memory_type="experiment_fact",
            )
            assert (await memory_service.apply_decision(ev)).status == "applied"

            # 第一次同步：BM25 成功，向量因 Embedding 异常失败
            first_sync = await retry_service.process_pending_index_jobs()
            assert first_sync.scanned == 2
            assert first_sync.synced == 1
            assert first_sync.failed == 1
            row = await runtime.memory.get_memory("m-drop")
            assert row is not None and row.extra["vector_sync_status"] == "failed"

            # 恢复 Embedding 后再次同步：只补算失败的向量任务，不会重复插入记忆
            embedding.fail_keywords.clear()
            second_sync = await retry_service.process_pending_index_jobs()
            assert second_sync.scanned == 1
            assert second_sync.synced == 1
            assert second_sync.failed == 0
            row_synced = await runtime.memory.get_memory("m-drop")
            assert row_synced is not None and row_synced.extra["vector_sync_status"] == "synced"

            # 模拟过期版本写入：先更新记忆到 revision=2，再尝试以 expected_revision=1 写入旧向量
            assert await runtime.memory.update_memory("m-drop", content="dropout 0.1")
            stale_ok = await runtime.vector_store.upsert_embedding(
                memory_id="m-drop",
                conversation_id="conv-1",
                embedding=[1.0, 0.0, 0.0, 0.0],
                embedding_model="stub-embed-v1",
                expected_revision=1,
            )
            assert stale_ok is False
        finally:
            await runtime.close()

    asyncio.run(_run())


def test_cache_bus_recovery_after_restart_and_graceful_app_close(tmp_path: Path) -> None:
    """10. 持久化待处理事件在重启后恢复，且 AppRuntime.close() 优雅排空已接收事件。"""

    async def _run() -> None:
        sql_dir = f"{tmp_path}/"

        # 阶段 A：模拟进程 1 仅把事件持久化到 SQLite 后就异常退出（尚未消费）
        runtime1 = StoreRuntime(sql_dir, vector_dimension=4)
        await runtime1.init_db()
        try:
            pending_ev = _make_event(
                event_id="ev-recover-1",
                conversation_id="conv-1",
                new_memory_id="m-recovered",
                memory_content="ResNet18 on CIFAR-10 recovered",
                memory_type="experiment_fact",
            )
            bus1 = CacheBus(save_event=runtime1.memory.save_decision_event)
            await bus1.enqueue(pending_ev)
        finally:
            await runtime1.close()

        # 阶段 B：模拟重启后的进程 2 启动 CacheBus + MemorySyncWorker 自动恢复并完成同步
        runtime2 = StoreRuntime(sql_dir, vector_dimension=4)
        await runtime2.init_db()
        try:
            embedding = _StubEmbedding()
            memory_service = build_memory_service(
                memory_repo=runtime2.memory,
                embedding=embedding,
                vector_store=runtime2.vector_store,
                with_keyword_index=True,
            )
            retry_service = MemoryRetryService(
                memory_repo=runtime2.memory,
                vector_store=runtime2.vector_store,
                embedding=embedding,
                keyword_index=memory_service.keyword_index,
                initial_backoff_seconds=0.0,
            )
            sync_worker = MemorySyncWorker(retry_service, interval_seconds=60.0)
            memory_service.on_index_work = sync_worker.notify

            bus2 = CacheBus(
                save_event=runtime2.memory.save_decision_event,
                list_pending_events=runtime2.memory.list_pending_decisions,
                fail_event=runtime2.memory.fail_decision_event,
                recovery_interval_seconds=0.2,
            )
            bus2.set_handler(make_cache_handler(memory_service))

            bus_task = asyncio.create_task(bus2.run_forever())
            sync_task = asyncio.create_task(sync_worker.run_forever())
            try:
                # 同时验证在线入队 + 恢复消费 + 即时唤醒索引同步
                live_ev = _make_event(
                    event_id="ev-live-2",
                    conversation_id="conv-1",
                    new_memory_id="m-live",
                    memory_content="batch_size 64 live",
                    memory_type="experiment_fact",
                )
                await bus2.enqueue(live_ev)

                # 等待事件落库与索引同步完成
                for _ in range(50):
                    r1 = await runtime2.memory.get_memory("m-recovered")
                    r2 = await runtime2.memory.get_memory("m-live")
                    if (
                        r1 is not None
                        and r2 is not None
                        and r1.extra["vector_sync_status"] == "synced"
                        and r2.extra["vector_sync_status"] == "synced"
                    ):
                        break
                    await asyncio.sleep(0.05)

                r1 = await runtime2.memory.get_memory("m-recovered")
                r2 = await runtime2.memory.get_memory("m-live")
                assert r1 is not None and r1.extra["vector_sync_status"] == "synced"
                assert r2 is not None and r2.extra["vector_sync_status"] == "synced"
            finally:
                bus2.stop()
                sync_worker.stop()
                await asyncio.wait_for(bus_task, timeout=2.0)
                await asyncio.wait_for(sync_task, timeout=2.0)
        finally:
            await runtime2.close()

        # 阶段 C：验证 build_domain + build_app 组装与 AppRuntime.close() 优雅排空
        runtime3 = StoreRuntime(sql_dir, vector_dimension=4)
        await runtime3.init_db()
        embedding3 = _StubEmbedding()
        settings = SimpleNamespace(
            mcp_config_file=None,
            workspace_dir=str(tmp_path / "workspace"),
            backend="docker",
            image="agent-forge-sandbox:latest",
            cpu_limit=1.0,
            memory_limit="512m",
            writable_cache_mounts=False,
            network_enabled=False,
            model="test-model",
            light_model=None,
            max_iterations=4,
            max_tokens=1024,
            llm_max_retries=1,
            llm_retry_base_delay_seconds=0.1,
            llm_retry_max_delay_seconds=1.0,
            approval_timeout_seconds=10.0,
            agent_max_concurrent_runs=2,
            dimension=4,
        )
        infra = SimpleNamespace(
            settings=settings,
            store=runtime3,
            provider=object(),
            embedding=embedding3,
            vector_store=runtime3.vector_store,
        )
        mcp_stub = SimpleNamespace(start=AsyncMock(), aclose=AsyncMock(), tool_names=lambda _: [])
        sandbox_stub = SimpleNamespace(aclose=AsyncMock())

        with (
            patch("app.agent.bootstrap.domain.MCPClientManager", return_value=mcp_stub),
            patch("app.agent.bootstrap.domain.SandboxToolManager", return_value=sandbox_stub),
            patch("app.agent.bootstrap.domain.load_plugins", return_value=[]),
        ):
            domain = await build_domain(infra)  # type: ignore[arg-type]
            app_runtime = build_app(infra, domain)  # type: ignore[arg-type]
            await app_runtime.start()
            try:
                assert domain.memory_retry_service._keyword_index is domain.memory_service.keyword_index
                assert domain.memory_service.on_index_work is not None

                close_ev = _make_event(
                    event_id="ev-close-drain",
                    conversation_id="conv-1",
                    new_memory_id="m-drained",
                    memory_content="drained before shutdown",
                    memory_type="research_progress",
                )
                await app_runtime.cache_bus.enqueue(close_ev)
            finally:
                await app_runtime.close()
                await domain.close()

            drained = await runtime3.memory.get_memory("m-drained")
            assert drained is not None
            assert drained.content == "drained before shutdown"
            await runtime3.close()

    asyncio.run(_run())


def test_decision_handler_validation_and_cache_bus_guards() -> None:
    """校验 MemoryDecisionHandler 拒绝非法模型输出、空决策不入队以及 CacheBus 配置守卫。"""
    snapshots = [
        MemoryCandidateSnapshot("m1", "old memory", "experiment_fact", 1),
    ]

    # 1. 无新增、无 Same、无 Conflict -> 返回 None（无需入队）
    noop = MemoryDecisionHandler._parse_decision_event(
        raw_content=json.dumps(
            {
                "reason": "没有需要保存或更新的信息",
                "memory": None,
                "candidate_decisions": [{"id": "m1", "action": "NotSame"}],
            },
            ensure_ascii=False,
        ),
        conversation_id="conv-1",
        snapshots=snapshots,
    )
    assert noop is None

    # 2. 遗漏候选 ID / 未知候选 ID / memory=null 却带 memory_type -> 拒绝
    invalid_payloads = [
        {"reason": "missing", "memory": None, "candidate_decisions": []},
        {
            "reason": "unknown id",
            "memory": None,
            "candidate_decisions": [{"id": "unknown", "action": "Same"}],
        },
        {
            "reason": "memory_type with null memory",
            "memory": None,
            "memory_type": "experiment_fact",
            "candidate_decisions": [{"id": "m1", "action": "NotSame"}],
        },
        {
            "reason": "bad action",
            "memory": None,
            "candidate_decisions": [{"id": "m1", "action": "Delete"}],
        },
    ]
    for bad in invalid_payloads:
        with pytest.raises(ValueError):
            MemoryDecisionHandler._parse_decision_event(
                raw_content=json.dumps(bad, ensure_ascii=False),
                conversation_id="conv-1",
                snapshots=snapshots,
            )

    # 3. CacheBus 未注册 handler 启动时报错；cache_handler 拒绝未知事件类型
    async def _run_guards() -> None:
        bus = CacheBus()
        with pytest.raises(RuntimeError, match="handler"):
            await bus.run_forever()

        handler = make_cache_handler(SimpleNamespace())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="Unsupported cache event type"):
            await handler(object())  # type: ignore[arg-type]

    asyncio.run(_run_guards())

