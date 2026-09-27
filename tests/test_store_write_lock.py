from __future__ import annotations

import sqlite3

import pytest

from app.memory.store.conversation_store import ConversationStore
from app.memory.store_adapter import StoreAdapter


def test_store_adapter_shares_one_write_lock(tmp_path) -> None:
    adapter = StoreAdapter(str(tmp_path / "shared-lock.db"))

    try:
        stores = (
            adapter._conversations,
            adapter._experiments,
            adapter._metrics,
            adapter._agent,
            adapter._approvals,
            adapter._memory_store,
        )
        assert all(store._write_lock is adapter._write_lock for store in stores)
    finally:
        adapter.close()


def test_connection_configures_busy_timeout(tmp_path) -> None:
    store = ConversationStore(str(tmp_path / "busy-timeout.db"))

    try:
        conn = store._get_conn()
        busy_timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        assert busy_timeout == 30_000
    finally:
        store.close()


def test_transaction_rolls_back_and_releases_lock_after_failure(tmp_path) -> None:
    store = ConversationStore(str(tmp_path / "rollback.db"))
    store.init_db()

    try:
        with pytest.raises(sqlite3.OperationalError):
            with store._tx() as conn:
                conn.execute("INSERT INTO missing_table VALUES (1)")

        with store._tx() as conn:
            conn.execute(
                "INSERT INTO conversations "
                "(id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                ("conversation-1", "test", "now", "now"),
            )

        row = store._get_conn().execute(
            "SELECT title FROM conversations WHERE id = ?",
            ("conversation-1",),
        ).fetchone()
        assert row is not None
        assert row["title"] == "test"
    finally:
        store.close()
