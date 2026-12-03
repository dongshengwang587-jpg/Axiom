"""附件表兼容迁移：保留已存在的数据，未绑定消息使用 SQL NULL。"""

import aiosqlite

from app.agent.store.sqlstore.base import ATTACHMENTS_SCHEMA

SUBMISSIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS web_message_submissions (
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    run_id TEXT NOT NULL UNIQUE,
    message_id TEXT NOT NULL UNIQUE,
    content TEXT NOT NULL,
    files_json TEXT NOT NULL,
    status TEXT NOT NULL,
    result_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (conversation_id, request_id)
);
"""


async def migrate_attachments(conn: aiosqlite.Connection) -> None:
    await conn.executescript(ATTACHMENTS_SCHEMA)
    columns = {row["name"]: row for row in await (await conn.execute("PRAGMA table_info(attachments)")).fetchall()}
    # executescript 会隐式提交，因此重建过程逐条执行并放在同一事务中。
    await conn.execute("BEGIN IMMEDIATE")
    try:
        if columns["message_id"]["notnull"]:
            await conn.execute("ALTER TABLE attachments RENAME TO attachments_legacy")
            create_table = ATTACHMENTS_SCHEMA.split(";")[0]
            await conn.execute(create_table)
            extra = [name if name in columns else default for name, default in (
                ("source", "'local'"), ("staging_path", "NULL"), ("expires_at", "NULL"),
            )]
            await conn.execute(
                "INSERT INTO attachments SELECT id, conversation_id, "
                "CASE WHEN message_id IN ('None', '') THEN NULL ELSE message_id END, "
                "original_name, storage_path, upload_status, size_bytes, created_at, updated_at, "
                + ", ".join(extra) + " FROM attachments_legacy"
            )
            await conn.execute("DROP TABLE attachments_legacy")
        else:
            for name, definition in (("source", "TEXT NOT NULL DEFAULT 'local'"),
                                     ("staging_path", "TEXT"), ("expires_at", "TEXT")):
                if name not in columns:
                    await conn.execute(f"ALTER TABLE attachments ADD COLUMN {name} {definition}")
            await conn.execute("UPDATE attachments SET message_id = NULL WHERE message_id IN ('None', '')")
        for statement in ATTACHMENTS_SCHEMA.split(";")[1:]:
            if statement.strip():
                await conn.execute(statement)
        await conn.execute(SUBMISSIONS_SCHEMA)
        await conn.commit()
    except BaseException:
        await conn.rollback()
        raise
