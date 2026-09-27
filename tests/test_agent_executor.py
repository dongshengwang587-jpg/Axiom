from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from app.agent.bus.events import InboundMessage
from app.agent.llm.core import AgentExecutor
from app.agent.llm.errors import LLMRequestError, LLMServerError


class FakeContextBuilder:
    async def build(self, chat_id: str, content: str) -> dict[str, Any]:
        return {"chat_id": chat_id, "content": content}


class FakeRouter:
    def route(self, content: str) -> Any:
        return SimpleNamespace(
            requires_tools=False,
            risk_level="read_only",
            to_dict=lambda: {"intent": "general"},
        )


class FakeProvider:
    def build_initial_messages(
        self,
        system_content: str,
        user_content: str,
    ) -> list[dict[str, Any]]:
        return [{"role": "user", "content": user_content}]


class FailingReasoner:
    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.calls = 0

    async def run(self, context: Any, policy: Any) -> Any:
        self.calls += 1
        raise self.error


def _executor(reasoner: FailingReasoner) -> AgentExecutor:
    return AgentExecutor(
        reasoner=reasoner,  # type: ignore[arg-type]
        action=SimpleNamespace(),  # type: ignore[arg-type]
        provider=FakeProvider(),  # type: ignore[arg-type]
        context=FakeContextBuilder(),  # type: ignore[arg-type]
        task_router=FakeRouter(),  # type: ignore[arg-type]
    )


def _message() -> InboundMessage:
    return InboundMessage(
        channel="test",
        sender="tester",
        chat_id="chat-1",
        content="hello",
    )


def test_retryable_failure_returns_temporary_service_message() -> None:
    reasoner = FailingReasoner(LLMServerError("unavailable"))

    response = asyncio.run(_executor(reasoner).execute(_message(), max_iterations=6))

    assert response is not None
    assert response.content == "模型服务暂时不可用，请稍后重试。"
    assert reasoner.calls == 1


def test_non_retryable_failure_returns_configuration_message() -> None:
    reasoner = FailingReasoner(LLMRequestError("invalid request"))

    response = asyncio.run(_executor(reasoner).execute(_message(), max_iterations=6))

    assert response is not None
    assert response.content == "模型请求无法完成，请检查模型配置或请求内容。"
    assert reasoner.calls == 1


def test_cancelled_error_propagates_from_executor() -> None:
    reasoner = FailingReasoner(asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(_executor(reasoner).execute(_message(), max_iterations=6))

    assert reasoner.calls == 1
