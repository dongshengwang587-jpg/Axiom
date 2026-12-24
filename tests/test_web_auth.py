"""使用临时数据库验证账号创建和完整 FastAPI 登录生命周期。"""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent.bootstrap import infra
from app.agent.config import Settings
from app.entrance.web import create_user
from app.entrance.web.control.routes.auth import COOKIE_NAME

ACCOUNT = {"username": "alice@example.org", "password": "local-test-passphrase"}


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    settings = Settings(
        _env_file=None,
        sql_dir=f"{tmp_path}/",
        workspace_dir=str(tmp_path / "workspace"),
        log_dir=str(tmp_path / "logs"),
        openai_api_key="offline",
        zhipuai_api_key="offline",
        embedding_model_choice="zhipu",
        mcp_config_file=None,
    )
    monkeypatch.setattr(infra, "get_settings", lambda: settings)
    monkeypatch.setattr(create_user, "get_settings", lambda: settings)
    asyncio.run(create_user.create_user(**ACCOUNT))
    return tmp_path / "training_agent.db"


def test_create_user(database: Path) -> None:
    with pytest.raises(ValueError, match="已存在"):
        asyncio.run(create_user.create_user(" ALICE@example.org ", "another-test-password"))
    with pytest.raises(ValueError, match="密码"):
        asyncio.run(create_user.create_user("bob", "short"))
    with pytest.raises(ValueError, match="用户名"):
        asyncio.run(create_user.create_user("   ", ACCOUNT["password"]))
    asyncio.run(create_user.create_user("研究员", ACCOUNT["password"]))
    with closing(sqlite3.connect(database)) as db:
        rows = db.execute("SELECT password_hash FROM users").fetchall()
        assert len(rows) == 2 and rows[0] != rows[1]
        assert all(ACCOUNT["password"] not in row[0] for row in rows)


def test_register_then_login(database: Path) -> None:
    from app.entrance.web.main import app

    account = {"username": "  研究员B  ", "password": "  密码保留空格-123456  "}
    with TestClient(app) as client:
        response = client.post("/auth/v1/register", json=account)
        assert response.status_code == 201
        assert set(response.json()) == {"id", "username"}
        assert response.json()["username"] == "研究员B"
        assert COOKIE_NAME not in client.cookies
        assert client.get("/auth/v1/me").status_code == 401
        duplicate = client.post(
            "/auth/v1/register", json={"username": "研究员b", "password": "another-password"}
        )
        assert duplicate.status_code == 409
        assert "another-password" not in duplicate.text
        assert client.post("/auth/v1/login", json=account).json() == response.json()
        assert client.get("/auth/v1/me").json() == response.json()
    with closing(sqlite3.connect(database)) as db:
        (encoded,) = db.execute(
            "SELECT password_hash FROM users WHERE username = ?", ("研究员B",)
        ).fetchone()
        assert account["password"] not in encoded


def test_invalid_registration(database: Path) -> None:
    from app.entrance.web.main import app

    valid = dict(ACCOUNT, username="new-user")
    with TestClient(app) as client:
        for payload in (
            dict(valid, username="   "),
            dict(valid, username="a\nb"),
            dict(valid, username="a" * 255),
            dict(valid, password="short"),
            dict(valid, password=" " * 12),
            dict(valid, password="x" * 257),
            dict(valid, role="admin"),
            [valid],
        ):
            response = client.post("/auth/v1/register", json=payload)
            assert response.status_code == 422
            assert ACCOUNT["password"] not in response.text
            assert "short" not in response.text and "xxx" not in response.text
        assert COOKIE_NAME not in client.cookies
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


def test_login_and_logout(database: Path) -> None:
    from app.entrance.web.main import app

    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/auth/v1/me").status_code == 401
        assert "/auth/v1/login" in client.get("/openapi.json").json()["paths"]
        login = client.post("/auth/v1/login", json=ACCOUNT)
        assert login.status_code == 200
        assert set(login.json()) == {"id", "username"}
        assert login.json()["username"] == ACCOUNT["username"]
        assert login.headers["cache-control"] == "no-store"
        for flag in ("httponly", "secure", "samesite=strict", "max-age="):
            assert flag in login.headers["set-cookie"].lower()
        assert client.get("/auth/v1/me").json() == login.json()
        first = client.cookies[COOKIE_NAME]
        assert client.post("/auth/v1/login", json=ACCOUNT).status_code == 200
        token = client.cookies[COOKIE_NAME]
        assert first != token
        with closing(sqlite3.connect(database)) as db:
            sessions = db.execute("SELECT token_hash FROM auth_sessions").fetchall()
            assert len(sessions) == 1 and sessions[0][0] != token
        assert client.post("/auth/v1/logout").status_code == 204
        assert COOKIE_NAME not in client.cookies
        client.cookies.set(COOKIE_NAME, token)
        assert client.get("/auth/v1/me").status_code == 401
        assert client.post("/auth/v1/logout").status_code == 204


def test_rejected_login_and_expiration(database: Path) -> None:
    from app.entrance.web.main import app

    with TestClient(app) as client:
        for payload in (dict(ACCOUNT, username="missing"), dict(ACCOUNT, password="wrong")):
            result = client.post("/auth/v1/login", json=payload)
            assert result.status_code == 401
            assert result.json() == {"detail": "用户名或密码错误"}
            assert COOKIE_NAME not in client.cookies
        for payload in (dict(ACCOUNT, password="x" * 257), [ACCOUNT], dict(ACCOUNT, extra=True)):
            result = client.post("/auth/v1/login", json=payload)
            assert result.status_code == 422
            assert ACCOUNT["password"] not in result.text and "xxx" not in result.text
        assert client.post("/auth/v1/login", json=ACCOUNT).status_code == 200
        assert client.get("/auth/v1/me").status_code == 200
        with closing(sqlite3.connect(database)) as db:
            db.execute("UPDATE auth_sessions SET expires_at = 0")
            db.commit()
        assert client.get("/auth/v1/me").status_code == 401
