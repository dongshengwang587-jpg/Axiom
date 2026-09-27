from __future__ import annotations

import asyncio
from dataclasses import fields
from app.bus.events import InboundMessage, OutboundMessage
from app.looping.core import AgentWorker
from app.looping.ports import AgentWorkerConfig, AgentWorkerDeps, LLMConfig


class FakeExecutor:
    def __init__(self) -> None:
        self.calls: list[tuple[InboundMessage, int]] = []

    async def execute(
        self, msg: InboundMessage, max_iterations: int
    ) -> OutboundMessage:
        self.calls.append((msg, max_iterations))
        return OutboundMessage(channel=msg.channel, chat_id=msg.chat_id, content="ok")


def test_process_delegates_to_executor() -> None:
    executor = FakeExecutor()
    worker = AgentWorker(
        config=AgentWorkerConfig(llm=LLMConfig(max_iterations=7)),
        agent_deps=AgentWorkerDeps(
            bus=object(),  # type: ignore[arg-type]
            executor=executor,  # type: ignore[arg-type]
            memory_decision=object(),  # type: ignore[arg-type]
            cache_bus=object(),  # type: ignore[arg-type]
        ),
    )
    msg = InboundMessage(
        channel="test", chat_id="chat", sender="user", content="hello"
    )

    result = asyncio.run(worker.process(msg))

    assert result == OutboundMessage(channel="test", chat_id="chat", content="ok")
    assert executor.calls == [(msg, 7)]


def test_worker_dependencies_exclude_tools_and_provider() -> None:
    dependency_names = {item.name for item in fields(AgentWorkerDeps)}

    assert "executor" in dependency_names
    assert "tools" not in dependency_names
    assert "provider" not in dependency_names
