from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

import app.llm.provider as provider_module
from app.config import Settings
from app.llm.errors import LLMResponseError
from app.llm.provider import OpenAIProvider, build_provider


class FakeCompletions:
    def __init__(self, response: Any) -> None:
        self.response = response

    async def create(self, **kwargs: Any) -> Any:
        return self.response


class FakeClient:
    def __init__(self, response: Any) -> None:
        self.chat = SimpleNamespace(completions=FakeCompletions(response))
        self.close_calls = 0

    async def close(self) -> None:
        self.close_calls += 1


def _install_client(monkeypatch: Any, response: Any) -> tuple[FakeClient, dict[str, Any]]:
    client = FakeClient(response)
    constructor_kwargs: dict[str, Any] = {}

    def fake_async_openai(**kwargs: Any) -> FakeClient:
        constructor_kwargs.update(kwargs)
        return client

    monkeypatch.setattr(provider_module, "AsyncOpenAI", fake_async_openai)
    return client, constructor_kwargs


def test_chat_rejects_empty_choices(monkeypatch: Any) -> None:
    _install_client(monkeypatch, SimpleNamespace(choices=[]))
    provider = OpenAIProvider(model="test", api_key="key", base_url="http://test")

    with pytest.raises(LLMResponseError, match="no choices"):
        asyncio.run(provider.chat([], []))


def test_chat_rejects_invalid_tool_arguments_json(monkeypatch: Any) -> None:
    tool_call = SimpleNamespace(
        id="call-1",
        function=SimpleNamespace(name="status", arguments="{invalid"),
    )
    message = SimpleNamespace(content=None, tool_calls=[tool_call])
    _install_client(
        monkeypatch,
        SimpleNamespace(choices=[SimpleNamespace(message=message)]),
    )
    provider = OpenAIProvider(model="test", api_key="key", base_url="http://test")

    with pytest.raises(LLMResponseError, match="Invalid JSON arguments"):
        asyncio.run(provider.chat([], []))


def test_chat_rejects_non_object_tool_arguments(monkeypatch: Any) -> None:
    tool_call = SimpleNamespace(
        id="call-1",
        function=SimpleNamespace(name="status", arguments="[]"),
    )
    message = SimpleNamespace(content=None, tool_calls=[tool_call])
    _install_client(
        monkeypatch,
        SimpleNamespace(choices=[SimpleNamespace(message=message)]),
    )
    provider = OpenAIProvider(model="test", api_key="key", base_url="http://test")

    with pytest.raises(LLMResponseError, match="must be a JSON object"):
        asyncio.run(provider.chat([], []))


def test_chat_parses_valid_tool_call(monkeypatch: Any) -> None:
    tool_call = SimpleNamespace(
        id="call-1",
        function=SimpleNamespace(name="status", arguments='{"id": "exp-1"}'),
    )
    message = SimpleNamespace(content=None, tool_calls=[tool_call])
    _install_client(
        monkeypatch,
        SimpleNamespace(choices=[SimpleNamespace(message=message)]),
    )
    provider = OpenAIProvider(model="test", api_key="key", base_url="http://test")

    response = asyncio.run(provider.chat([], []))

    assert response.content == ""
    assert response.tool_calls[0].name == "status"
    assert response.tool_calls[0].arguments == {"id": "exp-1"}


def test_provider_reuses_client_and_disables_sdk_retries(monkeypatch: Any) -> None:
    message = SimpleNamespace(content="ok", tool_calls=[])
    client, constructor_kwargs = _install_client(
        monkeypatch,
        SimpleNamespace(choices=[SimpleNamespace(message=message)]),
    )

    provider = OpenAIProvider(
        model="test",
        api_key="key",
        base_url=None,
    )
    first = asyncio.run(provider.chat([], []))
    second = asyncio.run(provider.chat([], []))

    assert first.content == "ok"
    assert second.content == "ok"
    assert provider._client is client
    assert constructor_kwargs == {
        "api_key": "key",
        "base_url": None,
        "max_retries": 0,
    }


def test_provider_close_is_idempotent(monkeypatch: Any) -> None:
    client, _ = _install_client(monkeypatch, SimpleNamespace(choices=[]))
    provider = OpenAIProvider(model="test", api_key="key")

    async def close_twice() -> None:
        await provider.close()
        await provider.close()

    asyncio.run(close_twice())

    assert client.close_calls == 1


def test_closed_provider_rejects_chat(monkeypatch: Any) -> None:
    _install_client(monkeypatch, SimpleNamespace(choices=[]))
    provider = OpenAIProvider(model="test", api_key="key")

    async def close_then_chat() -> None:
        await provider.close()
        await provider.chat([], [])

    with pytest.raises(RuntimeError, match="already been closed"):
        asyncio.run(close_then_chat())


def test_build_provider_preserves_default_base_url(monkeypatch: Any) -> None:
    _, constructor_kwargs = _install_client(monkeypatch, SimpleNamespace(choices=[]))

    provider = build_provider(
        Settings(openai_api_key="key", base_url=None, _env_file=None)
    )

    assert provider.base_url is None
    assert constructor_kwargs["base_url"] is None
    assert constructor_kwargs["max_retries"] == 0
