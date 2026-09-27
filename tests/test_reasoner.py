from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.llm.errors import LLMRequestError, LLMServerError, LLMTimeoutError
from app.llm.types import LLMResponse
from app.react.reasoner import Reasoner


class FakeTools:
    def __init__(self) -> None:
        self.permissions: list[set[str] | None] = []

    def get_tool_schemas(
        self,
        permissions: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        self.permissions.append(permissions)
        return [{"name": "status"}]


class FakeProvider:
    def __init__(self, outcomes: list[LLMResponse | BaseException]) -> None:
        self.outcomes = outcomes
        self.calls: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []

    def format_tools(self, schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"type": "function", "function": schema} for schema in schemas]

    async def chat(
        self,
        context: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        self.calls.append((context, tools))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _reasoner(provider: FakeProvider, tools: FakeTools, **kwargs: Any) -> Reasoner:
    return Reasoner(
        provider=provider,  # type: ignore[arg-type]
        tools=tools,  # type: ignore[arg-type]
        retry_base_delay=0,
        retry_max_delay=0,
        **kwargs,
    )


def test_read_only_policy_exposes_only_read_only_tools() -> None:
    provider = FakeProvider([LLMResponse("ok", [])])
    tools = FakeTools()

    result = asyncio.run(
        _reasoner(provider, tools).run(
            [],
            {"requires_tools": True, "risk_level": "read_only"},
        )
    )

    assert result.content == "ok"
    assert tools.permissions == [{"read_only"}]
    assert provider.calls[0][1] == [
        {"type": "function", "function": {"name": "status"}}
    ]


def test_retryable_error_is_retried_without_consuming_context() -> None:
    context = [{"role": "user", "content": "status"}]
    provider = FakeProvider(
        [LLMServerError("temporary"), LLMResponse("recovered", [])]
    )

    result = asyncio.run(
        _reasoner(provider, FakeTools()).run(
            context,
            {"requires_tools": False},
        )
    )

    assert result.content == "recovered"
    assert len(provider.calls) == 2
    assert context == [{"role": "user", "content": "status"}]


def test_retryable_error_is_raised_after_retry_limit() -> None:
    provider = FakeProvider([LLMServerError("first"), LLMServerError("second")])

    with pytest.raises(LLMServerError, match="second"):
        asyncio.run(
            _reasoner(provider, FakeTools(), max_retries=1).run(
                [],
                {"requires_tools": False},
            )
        )

    assert len(provider.calls) == 2


def test_non_retryable_error_is_not_retried() -> None:
    provider = FakeProvider([LLMRequestError("invalid")])

    with pytest.raises(LLMRequestError, match="invalid"):
        asyncio.run(
            _reasoner(provider, FakeTools()).run(
                [],
                {"requires_tools": False},
            )
        )

    assert len(provider.calls) == 1


def test_wait_for_timeout_is_converted_to_retryable_timeout() -> None:
    class SlowProvider(FakeProvider):
        async def chat(self, context: Any, tools: Any) -> LLMResponse:
            await asyncio.sleep(1)
            return LLMResponse("late", [])

    reasoner = _reasoner(SlowProvider([]), FakeTools(), timeout=0.001, max_retries=0)

    with pytest.raises(LLMTimeoutError):
        asyncio.run(reasoner.run([], {"requires_tools": False}))


def test_cancelled_error_is_not_retried() -> None:
    provider = FakeProvider([asyncio.CancelledError()])

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            _reasoner(provider, FakeTools()).run([], {"requires_tools": False})
        )

    assert len(provider.calls) == 1


def test_unknown_risk_level_is_rejected_before_provider_call() -> None:
    provider = FakeProvider([LLMResponse("unused", [])])

    with pytest.raises(ValueError, match="Unsupported risk_level"):
        asyncio.run(
            _reasoner(provider, FakeTools()).run(
                [],
                {"requires_tools": True, "risk_level": "unknown"},
            )
        )

    assert provider.calls == []
