from __future__ import annotations

from app.memory.store.memory_store import MemoryStore


def _insert_memory(
    store: MemoryStore,
    *,
    memory_id: str,
    conversation_id: str,
    memory_type: str,
    status: str,
    vector_sync_status: str,
    created_at: str,
) -> None:
    with store._tx() as conn:
        conn.execute(
            "INSERT INTO memory_entries "
            "(id, conversation_id, content, memory_type, metadata_json, status, "
            "vector_sync_status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                memory_id,
                conversation_id,
                f"content-{memory_id}",
                memory_type,
                "{}",
                status,
                vector_sync_status,
                created_at,
                created_at,
            ),
        )


def test_list_memories_by_status_returns_matches_from_all_conversations() -> None:
    store = MemoryStore(":memory:")
    store.init_db()
    _insert_memory(
        store,
        memory_id="active-a",
        conversation_id="conversation-a",
        memory_type="fact",
        status="active",
        vector_sync_status="synced",
        created_at="2026-01-01T00:00:00+00:00",
    )
    _insert_memory(
        store,
        memory_id="active-b",
        conversation_id="conversation-b",
        memory_type="preference",
        status="active",
        vector_sync_status="pending",
        created_at="2026-01-02T00:00:00+00:00",
    )
    _insert_memory(
        store,
        memory_id="deleted",
        conversation_id="conversation-a",
        memory_type="fact",
        status="deleted",
        vector_sync_status="pending",
        created_at="2026-01-03T00:00:00+00:00",
    )

    memories = store.list_memories_by_status("active")

    assert [memory.id for memory in memories] == ["active-b", "active-a"]


def test_list_memories_by_vector_sync_status_returns_matches_from_all_conversations(
) -> None:
    store = MemoryStore(":memory:")
    store.init_db()
    _insert_memory(
        store,
        memory_id="pending-a",
        conversation_id="conversation-a",
        memory_type="fact",
        status="active",
        vector_sync_status="pending",
        created_at="2026-01-01T00:00:00+00:00",
    )
    _insert_memory(
        store,
        memory_id="pending-b",
        conversation_id="conversation-b",
        memory_type="fact",
        status="active",
        vector_sync_status="pending",
        created_at="2026-01-02T00:00:00+00:00",
    )
    _insert_memory(
        store,
        memory_id="synced",
        conversation_id="conversation-b",
        memory_type="fact",
        status="active",
        vector_sync_status="synced",
        created_at="2026-01-03T00:00:00+00:00",
    )

    memories = store.list_memories_by_vector_sync_status("pending", "fact")

    assert [memory.id for memory in memories] == ["pending-b", "pending-a"]
