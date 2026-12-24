"""本地账号登录。密码哈希在工作线程计算，登录凭据只向客户端签发一次。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

import anyio

from app.agent.store.sqlstore.auth_store import AuthStore, User

SESSION_TTL = 12 * 60 * 60
MAX_USERNAME = 254
MIN_PASSWORD = 12
MAX_PASSWORD = 256
# 固定版本和参数，不允许库中的数据任意指定内存开销。
_HASH_PREFIX = "scrypt$32768$8$3"
_DUMMY_HASH = f"{_HASH_PREFIX}${'00' * 16}${'00' * 32}"


def _hash_password(password: str, salt: bytes) -> str:
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2, dklen=32
    )
    return f"{_HASH_PREFIX}${salt.hex()}${digest.hex()}"


def _verify_password(password: str, encoded: str) -> bool:
    try:
        prefix, salt_hex, _ = encoded.rsplit("$", 2)
        if prefix != _HASH_PREFIX or len(salt_hex) != 32 or not encoded.isascii():
            return False
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    return hmac.compare_digest(_hash_password(password, salt), encoded)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class InvalidRegistration(ValueError):
    """账号或密码不符合注册规则。"""


class AuthService:
    def __init__(self, store: AuthStore) -> None:
        self._store = store
        self._hash_limit = anyio.CapacityLimiter(2)

    async def create_user(self, username: str, password: str) -> User:
        username = username.strip()
        if not 1 <= len(username) <= MAX_USERNAME or not username.isprintable():
            raise InvalidRegistration(f"用户名须为 1 至 {MAX_USERNAME} 个可打印字符")
        if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD or not password.strip():
            raise InvalidRegistration(
                f"密码须为 {MIN_PASSWORD} 至 {MAX_PASSWORD} 个字符，且不能全为空格"
            )
        encoded = await anyio.to_thread.run_sync(
            _hash_password, password, secrets.token_bytes(16), limiter=self._hash_limit
        )
        return await self._store.add_user(username, encoded)

    async def login(
        self, username: str, password: str, previous_token: str | None = None
    ) -> tuple[User, str] | None:
        credentials = await self._store.credentials(username.strip())
        # 未知账号也进行一次相同开销的校验。
        valid = await anyio.to_thread.run_sync(
            _verify_password,
            password,
            credentials[1] if credentials else _DUMMY_HASH,
            limiter=self._hash_limit,
        )
        if not credentials or not valid:
            return None
        user, _ = credentials
        token = secrets.token_urlsafe(32)
        await self._store.create_session(
            user.id,
            _token_hash(token),
            int(time.time()) + SESSION_TTL,
            _token_hash(previous_token) if previous_token else None,
        )
        return user, token

    async def current_user(self, token: str | None) -> User | None:
        return await self._store.session_user(_token_hash(token)) if token else None

    async def logout(self, token: str | None) -> None:
        if token:
            await self._store.revoke_session(_token_hash(token))
