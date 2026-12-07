from __future__ import annotations

import asyncio
import math
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.agent.bootstrap.app import build_app
from app.agent.bootstrap.domain import build_domain
from app.agent.embedding.base import EmbeddingClient
from app.agent.memory.memory import build_memory_service
from app.agent.memory.retry import MemoryRetryService
from app.agent.store.sqlstore.memory_store import MemoryStore
from app.agent.store.store_runtime import StoreRuntime
from app.agent.store.vectorstore import sqlite_store as sqlite_store_module
from app.agent.store.vectorstore.sqlite_store import SqliteVectorStore


class _FakeEmbeddingClient(EmbeddingClient):
    """确定性离线 Embedding Stub，可按需触发失败。"""

    def __init__(
        self,
        mapping: dict[str, list[float]] | None = None,
        *,
        model_name: str = "test-embed-v1",
        dimension: int = 4,
        fail_texts: set[str] | None = None,
    ) -> None:
        self._mapping = mapping or {}
        self._model_name = model_name
        self._dimension = dimension
        self.fail_texts = fail_texts or set()

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed(self, text: str) -> list[float]:
        for marker in self.fail_texts:
            if marker in text:
                raise RuntimeError(f"simulated embedding failure for {marker}")
        for key, vec in self._mapping.items():
            if key in text:
                return list(vec)
        return [1.0] + [0.0] * (self._dimension - 1)

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [await self.embed(t) for t in texts]

    async def close(self) -> None:
        return None


def test_sqlite_vector_store_upsert_search_filter_and_cascade_delete(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test_vectors.db")

    async def _run() -> None:
        memory_store = MemoryStore(db_path)
        vector_store = SqliteVectorStore(db_path, dimension=3)
        try:
            await memory_store.init_db()
            await vector_store.init_store()

            await memory_store.add_memory(
                "conv-1",
                "PyTorch学习率设置为1e-4",
                memory_type="fact",
                metadata={"user_message": "PyTorch学习率设置为1e-4", "assistant_response": "已记录"},
                memory_id="m1",
            )
            await memory_store.add_memory(
                "conv-1",
                "使用AdamW优化器",
                memory_type="preference",
                metadata={"user_message": "使用AdamW优化器", "assistant_response": "收到"},
                memory_id="m2",
            )
            await memory_store.add_memory(
                "conv-2",
                "另一个会话的PyTorch学习率",
                memory_type="fact",
                metadata={"user_message": "另一个会话的PyTorch学习率", "assistant_response": "ok"},
                memory_id="m3",
            )

            assert await vector_store.upsert_embedding(
                memory_id="m1",
                conversation_id="conv-1",
                embedding=[1.0, 0.0, 0.0],
                embedding_model="embed-v1",
            )
            assert await vector_store.upsert_embedding(
                memory_id="m2",
                conversation_id="conv-1",
                embedding=[0.6, 0.8, 0.0],
                embedding_model="embed-v1",
            )
            assert await vector_store.upsert_embedding(
                memory_id="m3",
                conversation_id="conv-2",
                embedding=[0.99, 0.01, 0.0],
                embedding_model="embed-v1",
            )

            # 1. 按会话隔离检索：仅返回 conv-1 的结果且按余弦相似度降序
            conv1_matches = await vector_store.similarity_search(
                [2.0, 0.0, 0.0],
                k=5,
                conversation_id="conv-1",
                embedding_model="embed-v1",
            )
            assert [m.id for m in conv1_matches] == ["m1", "m2"]
            assert conv1_matches[0].score == pytest.approx(1.0, abs=1e-5)
            assert conv1_matches[1].score == pytest.approx(0.6, abs=1e-5)
            assert conv1_matches[0].metadata["user_message"] == "PyTorch学习率设置为1e-4"

            # 2. 按 memory_type 过滤
            pref_matches = await vector_store.similarity_search(
                [1.0, 0.0, 0.0],
                k=5,
                conversation_id="conv-1",
                memory_type="preference",
            )
            assert [m.id for m in pref_matches] == ["m2"]

            # 3. 跨会话全局检索（conversation_id=None）
            global_matches = await vector_store.similarity_search(
                [1.0, 0.0, 0.0],
                k=5,
                conversation_id=None,
            )
            assert [m.id for m in global_matches] == ["m1", "m3", "m2"]

            # 4. upsert 覆盖更新同一 memory_id 的向量
            assert await vector_store.upsert_embedding(
                memory_id="m2",
                conversation_id="conv-1",
                embedding=[0.0, 1.0, 0.0],
                embedding_model="embed-v1",
            )
            updated = await vector_store.similarity_search(
                [0.0, 1.0, 0.0],
                k=1,
                conversation_id="conv-1",
            )
            assert updated[0].id == "m2"
            assert updated[0].score == pytest.approx(1.0, abs=1e-5)

            # 5. 删除 memory_entries 自动级联删除 memory_vectors
            assert await memory_store.delete_memory("m1")
            after_delete = await vector_store.similarity_search(
                [1.0, 0.0, 0.0],
                k=5,
                conversation_id="conv-1",
            )
            assert [m.id for m in after_delete] == ["m2"]
        finally:
            await vector_store.close()
            await memory_store.close()

        with sqlite3.connect(db_path) as conn:
            remaining = conn.execute(
                "SELECT memory_id FROM memory_vectors ORDER BY memory_id"
            ).fetchall()
            assert [row[0] for row in remaining] == ["m2", "m3"]

    asyncio.run(_run())


def test_sqlite_vector_store_invalid_vectors_and_pure_python_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = str(tmp_path / "fallback.db")

    async def _run() -> None:
        memory_store = MemoryStore(db_path)
        vector_store = SqliteVectorStore(db_path, dimension=3)
        try:
            await memory_store.init_db()
            await vector_store.init_store()
            await memory_store.add_memory("conv-1", "a", memory_type="experiment_fact", memory_id="m1")
            await memory_store.add_memory("conv-1", "b", memory_type="experiment_fact", memory_id="m2")

            # 无效向量拒绝写入
            assert not await vector_store.upsert_embedding(
                memory_id="m1", conversation_id="conv-1", embedding=[]
            )
            assert not await vector_store.upsert_embedding(
                memory_id="m1", conversation_id="conv-1", embedding=[0.0, 0.0, 0.0]
            )
            assert not await vector_store.upsert_embedding(
                memory_id="m1", conversation_id="conv-1", embedding=[1.0, math.nan, 0.0]
            )
            assert not await vector_store.upsert_embedding(
                memory_id="m1", conversation_id="conv-1", embedding=[1.0, math.inf, 0.0]
            )

            assert await vector_store.upsert_embedding(
                memory_id="m1", conversation_id="conv-1", embedding=[1.0, 0.0, 0.0]
            )
            assert await vector_store.upsert_embedding(
                memory_id="m2", conversation_id="conv-1", embedding=[0.0, 1.0, 0.0]
            )

            # 维度不匹配或无效 query 返回空列表
            assert await vector_store.similarity_search([1.0, 0.0], k=3) == []
            assert await vector_store.similarity_search([0.0, 0.0, 0.0], k=3) == []
            assert await vector_store.similarity_search([1.0, 0.0, 0.0], k=0) == []

            # 验证纯 Python 回退与 numpy 结果一致
            numpy_results = await vector_store.similarity_search(
                [0.8, 0.6, 0.0], k=2, conversation_id="conv-1"
            )
            monkeypatch.setattr(sqlite_store_module, "_np", None)
            py_results = await vector_store.similarity_search(
                [0.8, 0.6, 0.0], k=2, conversation_id="conv-1"
            )
            assert [r.id for r in py_results] == [r.id for r in numpy_results]
            for py_item, np_item in zip(py_results, numpy_results, strict=True):
                assert py_item.score == pytest.approx(np_item.score, abs=1e-5)
        finally:
            await vector_store.close()
            await memory_store.close()

    asyncio.run(_run())


def test_memory_service_end_to_end_isolation_and_retry(tmp_path: Path) -> None:
    sql_dir = f"{tmp_path}/"

    async def _run() -> None:
        runtime = StoreRuntime(sql_dir, vector_dimension=4)
        await runtime.init_db()
        try:
            embedding = _FakeEmbeddingClient(
                mapping={
                    "batch_size": [1.0, 0.0, 0.0, 0.0],
                    "dropout": [0.0, 1.0, 0.0, 0.0],
                },
                fail_texts={"dropout"},
            )
            service = build_memory_service(
                memory_repo=runtime.memory,
                embedding=embedding,
                vector_store=runtime.vector_store,
                with_keyword_index=True,
            )
            await service.init_service()

            # conv-1 写入正常记忆
            m1_id = await service.add_memory("conv-1", "batch_size 设为 64", "experiment_fact")
            # conv-2 写入同样语义的记忆（验证不会串会话）
            await service.add_memory("conv-2", "batch_size 设为 128", "experiment_fact")
            # conv-1 写入时 Embedding API 暂时失败 -> 保持 pending，但 BM25 仍可查到
            m_pending_id = await service.add_memory(
                "conv-1", "dropout 调整为 0.2", "experiment_fact"
            )

            pending_row = await runtime.memory.get_memory(m_pending_id)
            assert pending_row is not None
            assert pending_row.extra["vector_sync_status"] == "pending"

            # 按 conv-1 检索 batch_size，不应返回 conv-2 的记忆
            conv1_hits = await service.retrieve(
                "batch_size", "batch_size", k=4, conversation_id="conv-1"
            )
            assert [hit["id"] for hit in conv1_hits] == [m1_id]
            assert conv1_hits[0]["source"] == "vector+bm25"

            # Embedding API 恢复后，MemoryRetryService 消费 memory_index_jobs 补算并落库本地 SQLite 向量
            embedding.fail_texts.clear()
            retry_service = MemoryRetryService(
                memory_repo=runtime.memory,
                vector_store=runtime.vector_store,
                embedding=embedding,
                keyword_index=service.keyword_index,
                max_attempts=2,
                initial_backoff_seconds=0.0,
            )
            retry_result = await retry_service.retry_pending_and_failed()
            assert retry_result.scanned >= 1
            assert retry_result.synced == retry_result.scanned
            assert retry_result.failed == 0

            synced_row = await runtime.memory.get_memory(m_pending_id)
            assert synced_row is not None
            assert synced_row.extra["vector_sync_status"] == "synced"

            dropout_hits = await service.retrieve(
                "dropout", "dropout", k=4, conversation_id="conv-1"
            )
            assert dropout_hits[0]["id"] == m_pending_id
            assert dropout_hits[0]["source"] == "vector+bm25"

            # 删除记忆后向量和 BM25 都不可再命中
            await service.delete_one_memory(m1_id)
            after_delete = await service.retrieve(
                "batch_size", "batch_size", k=4, conversation_id="conv-1"
            )
            assert all(hit["id"] != m1_id for hit in after_delete)
        finally:
            await runtime.close()

    asyncio.run(_run())


def test_offline_bootstrap_without_pinecone(tmp_path: Path) -> None:
    sql_dir = f"{tmp_path}/"
    workspace_dir = str(tmp_path / "workspace")

    async def _run() -> None:
        runtime = StoreRuntime(sql_dir, vector_dimension=4)
        await runtime.init_db()
        embedding = _FakeEmbeddingClient(dimension=4)
        settings = SimpleNamespace(
            mcp_config_file=None,
            workspace_dir=workspace_dir,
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
            store=runtime,
            provider=object(),
            embedding=embedding,
            vector_store=runtime.vector_store,
        )
        mcp_stub = SimpleNamespace(
            start=AsyncMock(),
            aclose=AsyncMock(),
            tool_names=lambda _: [],
        )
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
                assert not hasattr(domain, "conversation_vector_mapping_service")
                assert not hasattr(app_runtime, "conversation_vector_mapping_service")
                assert isinstance(domain.memory_service.vector_store, SqliteVectorStore)
            finally:
                await app_runtime.close()
                await domain.close()
                await runtime.close()

    asyncio.run(_run())


def test_sqlite_vector_store_concurrent_upserts(tmp_path: Path) -> None:
    db_path = str(tmp_path / "concurrent.db")

    async def _run() -> None:
        memory_store = MemoryStore(db_path)
        vector_store = SqliteVectorStore(db_path, dimension=3)
        try:
            await memory_store.init_db()
            await vector_store.init_store()
            for i in range(12):
                await memory_store.add_memory(
                    "conv-1", f"mem-{i}", memory_type="experiment_fact", memory_id=f"m-{i}"
                )

            results = await asyncio.gather(
                *[
                    vector_store.upsert_embedding(
                        memory_id=f"m-{i}",
                        conversation_id="conv-1",
                        embedding=[float(i + 1), 1.0, 0.5],
                        embedding_model="embed-v1",
                    )
                    for i in range(12)
                ]
            )
            assert all(results)

            matches = await vector_store.similarity_search(
                [12.0, 1.0, 0.5],
                k=12,
                conversation_id="conv-1",
            )
            assert len(matches) == 12
            assert matches[0].id == "m-11"
        finally:
            await vector_store.close()
            await memory_store.close()

    asyncio.run(_run())

