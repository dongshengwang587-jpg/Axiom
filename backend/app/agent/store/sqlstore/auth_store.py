"""Web 账号和登录会话。登录会话与 Agent 的聊天会话相互独立。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from app.agent.store.sqlstore.base import _JsonStore, _new_id, _utcnow


class UsernameAlreadyExists(ValueError):
    """用户名唯一约束冲突。"""


@dataclass(frozen=True, slots=True)
class User:
    id: str
    username: str


class AuthStore(_JsonStore):
    def __init__(self, db_path: str) -> None:
        super().__init__(db_path)
        self._lock = asyncio.Lock()

    async def init_db(self) -> None:
        async with self._lock, self._tx() as conn:
            await conn.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY NOT NULL,
                    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash TEXT PRIMARY KEY NOT NULL,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires
                    ON auth_sessions(expires_at);
            """)

    async def add_user(self, username: str, password_hash: str) -> User:
        user = User(_new_id(), username)
        async with self._lock, self._tx() as conn:
            cursor = await conn.execute(
                "INSERT INTO users (id, username, password_hash, created_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(username) DO NOTHING",
                (user.id, user.username, password_hash, _utcnow()),
            )
            if cursor.rowcount == 0:
                raise UsernameAlreadyExists("用户名已存在")
        return user

    async def credentials(self, username: str) -> tuple[User, str] | None:
        async with self._lock, self._tx() as conn:
            async with conn.execute(
                "SELECT id, username, password_hash FROM users WHERE username = ?", (username,)
            ) as cursor:
                row = await cursor.fetchone()
        return (User(row["id"], row["username"]), row["password_hash"]) if row else None

    async def create_session(
        self, user_id: str, token_hash: str, expires_at: int, previous_hash: str | None
    ) -> None:
        async with self._lock, self._tx() as conn:
            await conn.execute(
                "DELETE FROM auth_sessions WHERE expires_at <= strftime('%s', 'now') "
                "OR token_hash = ?",
                (previous_hash,),
            )
            await conn.execute(
                "INSERT INTO auth_sessions (user_id, token_hash, expires_at) VALUES (?, ?, ?)",
                (user_id, token_hash, expires_at),
            )

    async def session_user(self, token_hash: str) -> User | None:
        async with self._lock, self._tx() as conn:
            async with conn.execute(
                "SELECT u.id, u.username FROM users u JOIN auth_sessions s ON u.id = s.user_id "
                "WHERE s.token_hash = ? AND s.expires_at > strftime('%s', 'now')",
                (token_hash,),
            ) as cursor:
                row = await cursor.fetchone()
        return User(row["id"], row["username"]) if row else None

    async def revoke_session(self, token_hash: str) -> None:
        async with self._lock, self._tx() as conn:
            await conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))
