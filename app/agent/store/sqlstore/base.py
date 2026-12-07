"""SqlStore 基础设施层：共享 helpers、事务上下文、Schema 常量。

被各领域 Store 子类导入，不对外暴露具体实现。
"""
from __future__ import annotations


import json
import aiosqlite
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncGenerator


def _new_id() -> str:
    return str(uuid.uuid4())


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _json_loads(text: str | None) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text


CONVERSATIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL DEFAULT '新会话',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    metadata_json   TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id);
"""

EXPERIMENTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS experiments (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'created',
    config_json  TEXT NOT NULL DEFAULT '{}',
    started_at   TEXT,
    ended_at     TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_experiments_status ON experiments(status);

CREATE TABLE IF NOT EXISTS training_metrics (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id   TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    epoch           INTEGER NOT NULL,
    step            INTEGER NOT NULL,
    train_loss      REAL,
    val_loss        REAL,
    train_accuracy  REAL,
    val_accuracy    REAL,
    learning_rate   REAL,
    gradient_norm   REAL,
    gpu_utilization REAL,
    recorded_at     TEXT NOT NULL,
    UNIQUE(experiment_id, step)
);
CREATE INDEX IF NOT EXISTS idx_metrics_exp ON training_metrics(experiment_id);
CREATE INDEX IF NOT EXISTS idx_metrics_step ON training_metrics(step);

CREATE TABLE IF NOT EXISTS training_events (
    id            TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    event_type    TEXT NOT NULL,
    event_data    TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_exp ON training_events(experiment_id);
"""

ANOMALY_SCHEMA = """
CREATE TABLE IF NOT EXISTS anomalies (
    id            TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    anomaly_type  TEXT NOT NULL,
    severity      TEXT NOT NULL DEFAULT 'warning',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    status        TEXT NOT NULL DEFAULT 'open',
    detected_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_anomalies_exp ON anomalies(experiment_id);

CREATE TABLE IF NOT EXISTS diagnosis_records (
    id                  TEXT PRIMARY KEY,
    experiment_id       TEXT REFERENCES experiments(id) ON DELETE SET NULL,
    conversation_id     TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    summary             TEXT NOT NULL,
    evidence_json       TEXT NOT NULL DEFAULT '[]',
    recommendations_json TEXT NOT NULL DEFAULT '[]',
    created_at          TEXT NOT NULL
);
"""

AGENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_tasks (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    goal            TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'running',
    current_step    TEXT,
    state_json      TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_conv ON agent_tasks(conversation_id);

CREATE TABLE IF NOT EXISTS tool_calls (
    id             TEXT PRIMARY KEY,
    task_id        TEXT NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
    tool_name      TEXT NOT NULL,
    arguments_json TEXT NOT NULL DEFAULT '{}',
    result_json    TEXT NOT NULL DEFAULT '{}',
    status         TEXT NOT NULL,
    duration_ms    INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_toolcalls_task ON tool_calls(task_id);
"""

APPROVAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_requests (
      id            TEXT PRIMARY KEY,
      experiment_id TEXT REFERENCES experiments(id) ON DELETE SET NULL,
      tool_name     TEXT NOT NULL,
      arguments_json TEXT NOT NULL DEFAULT '{}',
      status        TEXT NOT NULL DEFAULT 'pending',
      requester     TEXT NOT NULL DEFAULT 'agent',
      approved_by   TEXT,
      created_at    TEXT NOT NULL,
      decided_at    TEXT
  );
  CREATE INDEX IF NOT EXISTS idx_approval_status ON approval_requests(status);

  CREATE TABLE IF NOT EXISTS training_commands (
      id            TEXT PRIMARY KEY,
      experiment_id TEXT REFERENCES experiments(id) ON DELETE SET NULL,
      command       TEXT NOT NULL,
      arguments_json TEXT NOT NULL DEFAULT '{}',
      status        TEXT NOT NULL DEFAULT 'queued',
      approval_request_id TEXT REFERENCES approval_requests(id) ON DELETE SET NULL,
      error_message TEXT,
      created_at    TEXT NOT NULL,
      started_at    TEXT,
      executed_at   TEXT
  );
  CREATE INDEX IF NOT EXISTS idx_commands_status ON training_commands(status);
"""

MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_entries (
    id            TEXT PRIMARY KEY,
    conversation_id    TEXT NOT NULL,
    content       TEXT NOT NULL,
    memory_type   TEXT NOT NULL DEFAULT 'fact',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded', 'deleted')),
    vector_sync_status TEXT NOT NULL DEFAULT 'pending' CHECK (vector_sync_status IN ('pending', 'synced', 'failed')), 
    revision INTEGER NOT NULL DEFAULT 1,
    last_mentioned_at TEXT,
    superseded_by TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mem_conversation ON memory_entries(conversation_id);
CREATE INDEX IF NOT EXISTS idx_mem_type ON memory_entries(memory_type);

CREATE TABLE IF NOT EXISTS memory_vectors (
    memory_id       TEXT PRIMARY KEY
        REFERENCES memory_entries(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL,
    embedding       BLOB NOT NULL,
    embedding_dim   INTEGER NOT NULL CHECK (embedding_dim > 0),
    embedding_model TEXT NOT NULL DEFAULT '',
    memory_revision INTEGER NOT NULL DEFAULT 1,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mem_vec_conv_dim ON memory_vectors(conversation_id, embedding_dim);
"""
ATTACHMENTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS attachments (
    id             TEXT PRIMARY KEY,
    conversation_id    TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id         TEXT,
    original_name      TEXT NOT NULL,
    storage_path       TEXT NOT NULL,
    upload_status      TEXT NOT NULL,
    size_bytes         INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    source             TEXT NOT NULL DEFAULT 'local',
    staging_path       TEXT,
    expires_at         TEXT
);
CREATE INDEX IF NOT EXISTS id_attachment_conversation ON attachments(conversation_id);
CREATE INDEX IF NOT EXISTS id_attachment_message ON attachments(message_id);
CREATE INDEX IF NOT EXISTS id_attachment_upload_status ON attachments(upload_status);
"""

WORKSPACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id             TEXT PRIMARY KEY,
    conversation_id    TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    file_path          TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS id_workspace_conversation ON workspaces(conversation_id);
"""
DROP_TABLES_SQL = """
    DROP TABLE IF EXISTS memory_vectors;
    DROP TABLE IF EXISTS memory_entries;
    DROP TABLE IF EXISTS tool_calls;
    DROP TABLE IF EXISTS training_commands;
    DROP TABLE IF EXISTS approval_requests;
    DROP TABLE IF EXISTS agent_tasks;
    DROP TABLE IF EXISTS diagnosis_records;
    DROP TABLE IF EXISTS anomalies;
    DROP TABLE IF EXISTS training_events;
    DROP TABLE IF EXISTS training_metrics;
    DROP TABLE IF EXISTS experiments;
    DROP TABLE IF EXISTS messages;
    DROP TABLE IF EXISTS conversations;
"""

ALL_SCHEMA_SQL = (
    CONVERSATIONS_SCHEMA
    + EXPERIMENTS_SCHEMA
    + ANOMALY_SCHEMA
    + AGENT_SCHEMA
    + APPROVAL_SCHEMA
    + MEMORY_SCHEMA
    + ATTACHMENTS_SCHEMA
    + WORKSPACE_SCHEMA
)


def row_to_dict(row):
    return dict(row) if row else None


class _JsonStore:
    """aiosqlite存储基类，提供连接管理和事务上下文。"""

    def __init__(
        self,
        db_path: str = "training_agent.db",
    ) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def _get_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            self._conn = await aiosqlite.connect(self.db_path, timeout=30.0)
            self._conn.row_factory = aiosqlite.Row
            await self._conn.execute("PRAGMA journal_mode=WAL")
            await self._conn.execute("PRAGMA foreign_keys=ON")
            await self._conn.execute("PRAGMA busy_timeout=30000")
        return self._conn

    @asynccontextmanager
    async def _tx(self) -> AsyncGenerator[aiosqlite.Connection]:
        conn = await self._get_conn()
        try:
            yield conn
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
