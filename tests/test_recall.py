"""记忆系统召回率评估。

用已知种子数据写入系统，然后用语义变体查询做检索，计算 recall@k。

用法:
    cd D:\\Pycharm\\Pt-agent
    python -m pytest tests/test_recall.py -v -s

第一次运行做 seed（写入种子数据），之后每次都会重新写入。
只测检索不写数据：设置 SKIP_SEED=1。

环境要求:
    .env 中需要 PINECONE_API_KEY, ZHIPUAI_API_KEY, EMBEDDING_URL, EMBEDDING_MODEL, DIMENSION
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from dataclasses import dataclass

import pytest

from app.config import Settings, get_settings
from app.memory.store.memory_store import MemoryStore
from app.memory.memory import MemoryService, build_memory_service
from app.memory.base import IndexConfig


pytestmark = pytest.mark.integration


# ═══════════════════════════════════════════════════════════════
# 种子数据集
# ═══════════════════════════════════════════════════════════════

@dataclass
class SeedEntry:
    memory: str
    queries: list[str]

SEED_DATA: list[SeedEntry] = [
    SeedEntry(
        memory="用户喜欢使用Python进行后端开发",
        queries=[
            "我是Python开发者",
            "我用Python写后端",
            "平时主要写什么语言",
            "后端用什么技术",
        ],
    ),
    SeedEntry(
        memory="用户目前使用VSCode作为主力编辑器",
        queries=[
            "我用VSCode写代码",
            "我的编辑器是VS Code",
            "你用什么IDE",
            "写代码用哪个编辑器",
        ],
    ),
    SeedEntry(
        memory="用户正在学习Rust语言",
        queries=[
            "我在学Rust",
            "最近在看Rust",
            "学什么新语言",
            "最近在学什么",
        ],
    ),
    SeedEntry(
        memory="用户从事AI和机器学习方向的工作",
        queries=[
            "我是做AI的",
            "我在搞机器学习",
            "我的方向是深度学习",
            "你是什么领域的",
        ],
    ),
    SeedEntry(
        memory="用户目前住在上海",
        queries=[
            "我在上海",
            "我住在上海",
            "你在哪个城市",
            "base在哪",
        ],
    ),
    SeedEntry(
        memory="用户使用PostgreSQL作为主数据库",
        queries=[
            "我用PostgreSQL",
            "数据库用的PG",
            "你用什么数据库",
            "用MySQL还是PG",
        ],
    ),
    SeedEntry(
        memory="用户有5年后端开发经验",
        queries=[
            "我做了5年后端",
            "你有几年经验",
            "你工作几年了",
            "干了多久开发",
        ],
    ),
    SeedEntry(
        memory="用户对系统设计和高并发架构感兴趣",
        queries=[
            "我喜欢系统设计",
            "我对高并发感兴趣",
            "你的技术兴趣是什么",
            "对什么技术感兴趣",
        ],
    ),
    SeedEntry(
        memory="用户使用Linux作为日常开发操作系统",
        queries=[
            "我用Linux开发",
            "我系统是Ubuntu",
            "你用什么操作系统",
            "Windows还是Mac还是Linux",
        ],
    ),
    SeedEntry(
        memory="用户每天喝咖啡保持专注",
        queries=[
            "我喜欢喝咖啡",
            "每天靠咖啡续命",
            "你有什么日常习惯",
            "平时喝咖啡吗",
        ],
    ),
]

INDEX_NAME = "memo"
NAMESPACE = "memory"
K_VALUES = [1, 3, 5]


# ═══════════════════════════════════════════════════════════════
# helpers
# ═══════════════════════════════════════════════════════════════

def _cleanup_seed(memory_service: MemoryService) -> None:
    """清理已有的种子记忆。"""
    for row in memory_service.memory_repo.list_memories_by_session("seed_test"):
        memory_service.memory_repo.delete_memory(row["id"])


async def _seed(memory_service: MemoryService, dimension: int) -> list[str]:
    """写入种子数据：Pinecone + SQLite 双写。返回 seed_id 列表。"""
    if os.getenv("SKIP_SEED") == "1":
        print("  SKIP_SEED=1，跳过写入")
        return []

    print(f"\n  正在写入 {len(SEED_DATA)} 条种子记忆 ...")
    _cleanup_seed(memory_service)

    config = IndexConfig(name=INDEX_NAME, dimension=dimension, extra={"namespace": NAMESPACE})
    ids: list[str] = []

    for i, entry in enumerate(SEED_DATA):
        seed_id = str(uuid.uuid4())
        vector = await memory_service.embedding.embed(entry.memory, dimension)

        # Pinecone
        metadata = {
            "user_message": entry.memory,
            "assistant_response": "",
            "memory_type": "seed",
            "session_id": "seed_test",
            "create_time": "2026-08-10T00:00:00+00:00",
        }
        memory_service.vector_store.insert_embedding(
            vectors=[(seed_id, vector, metadata)],
            config=config,
        )

        # SQLite
        memory_service.memory_repo.add_memory(
            session_id="seed_test",
            content=entry.memory,
            memory_type="seed",
            metadata={"source": "seed_test"},
        )

        ids.append(seed_id)
        print(f"    [{i+1}/{len(SEED_DATA)}] {entry.memory[:50]}")

    print("  等待 Pinecone 索引就绪 (3s) ...")
    await asyncio.sleep(3)
    print("  ✓ 写入完成\n")
    return ids


def _hit(results: list[dict], expected_memory: str, k: int) -> bool:
    """检查 top-k 中是否包含目标记忆。"""
    for r in results[:k]:
        if r.get("user_message", "").strip() == expected_memory.strip():
            return True
    return False


# ═══════════════════════════════════════════════════════════════
# fixtures
# ═══════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def _settings():
    return get_settings()

@pytest.fixture(scope="module")
def _svc(_settings: Settings):
    svc = build_memory_service(
        memory_repo=MemoryStore(db_path="training_agent.db"),
        embedding_api_key=_settings.zhipuai_api_key,
        embedding_base_url=_settings.embedding_url,
        embedding_model=_settings.embedding_model,
        pinecone_api_key=_settings.pinecone_api_key,
        with_keyword_index=True,
    )
    if svc.keyword_index is not None:
        svc.keyword_index.build()
    return svc

@pytest.fixture(scope="module")
def _dim(_settings: Settings):
    return _settings.dimension or 1024


# ═══════════════════════════════════════════════════════════════
# tests
# ═══════════════════════════════════════════════════════════════

def test_seed(_svc: MemoryService, _dim: int):
    asyncio.run(_seed(_svc, _dim))

@pytest.mark.integration
def test_recall(_svc: MemoryService, _dim: int):
    """对所有变体查询做检索，计算 recall@k。"""
    total = sum(len(e.queries) for e in SEED_DATA)
    stats: dict[int, int] = {k: 0 for k in K_VALUES}
    times: list[float] = []
    # 记录未命中详情
    missed: list[tuple[str, str, list[str]]] = []  # (memory, query, top_k_memories)

    print(f"\n  运行 {total} 次查询 ...")

    idx = 0
    for entry in SEED_DATA:
        for query in entry.queries:
            idx += 1
            started = time.perf_counter()
            results = asyncio.run(
                _svc.retrieve(query, _dim, k=max(K_VALUES))
            )
            elapsed = time.perf_counter() - started
            times.append(elapsed)

            print(f"    [{idx}/{total}] {elapsed*1000:.0f}ms  \"{query[:30]}\"", flush=True)

            for k in K_VALUES:
                if _hit(results, entry.memory, k):
                    stats[k] += 1

            # 记录 k=max 时的未命中
            top_memories = [r["user_message"][:60] for r in results[: max(K_VALUES)]]
            if not _hit(results, entry.memory, max(K_VALUES)):
                missed.append((entry.memory, query, top_memories))

    # ── 报告 ──
    avg_ms = sum(times) / len(times) * 1000
    print(f"\n{'='*60}")
    print("  记忆系统召回率评估")
    print(f"{'='*60}")
    print(f"  种子数: {len(SEED_DATA)}  查询数: {total}  平均延迟: {avg_ms:.0f}ms")
    print()
    for k in K_VALUES:
        hits = stats[k]
        rate = hits / total * 100
        bar = "█" * int(rate / 5) + "░" * (20 - int(rate / 5))
        print(f"  recall@{k:<3}  {bar}  {hits}/{total}  ({rate:.1f}%)")

    # ── 未命中详情 ──
    if missed:
        print(f"\n  ── 未命中详情 (recall@{max(K_VALUES)}) ──\n")
        for memory, query, top_list in missed:
            print(f"  目标记忆: {memory}")
            print(f"  查询:     {query}")
            print(f"  实际召回 top-{max(K_VALUES)}:")
            for i, m in enumerate(top_list, 1):
                marker = " ←" if m == memory[:60] else ""
                print(f"    [{i}] {m}{marker}")
            print()

    # ── 分记忆统计 ──
    print(f"  ── 分记忆召回率 (recall@{max(K_VALUES)}) ──\n")
    for entry in SEED_DATA:
        hits = 0
        for q in entry.queries:
            results = asyncio.run(_svc.retrieve(q, _dim, k=max(K_VALUES)))
            if _hit(results, entry.memory, max(K_VALUES)):
                hits += 1
        rate = hits / len(entry.queries) * 100
        bar = "█" * int(rate / 10) + "░" * (10 - int(rate / 10))
        print(f"  {bar} {rate:5.0f}%  {entry.memory[:50]}")

    # ── 断言 ──
    assert stats[max(K_VALUES)] / total >= 0.60, \
        f"recall@{max(K_VALUES)}={stats[max(K_VALUES)]/total*100:.1f}% 低于 60%"
    print(f"\n  ✓ recall@{max(K_VALUES)} >= 60% 通过")


def test_source_distribution(_svc: MemoryService, _dim: int):
    """统计检索结果中 vector / keyword 来源占比。"""
    vector_count = 0
    keyword_count = 0

    for entry in SEED_DATA:
        results = asyncio.run(_svc.retrieve(entry.queries[0], _dim, k=max(K_VALUES)))
        for r in results:
            if r.get("source") == "bm25":
                keyword_count += 1
            else:
                vector_count += 1

    total = vector_count + keyword_count
    if total == 0:
        print("\n  ⚠ 无检索结果，跳过来源统计")
        return

    print("\n  ── 检索来源分布 ──")
    print(f"  vector:  {vector_count} ({vector_count/total*100:.0f}%)")
    print(f"  bm25:    {keyword_count} ({keyword_count/total*100:.0f}%)\n")
