from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import pytest

from app.bootstrap.app import AppRuntime


@dataclass
class FakeWorker:
    started: asyncio.Event = field(default_factory=asyncio.Event)
    stopped: int = 0

    async def run_forever(self) -> None:
        self.started.set()
        await asyncio.Event().wait()

    async def dispatch_outbound(self) -> None:
        await self.run_forever()

    def stop(self) -> None:
        self.stopped += 1


@dataclass
class FakeStore:
    closed: int = 0

    def close(self) -> None:
        self.closed += 1


@dataclass
class FakeProvider:
    closed: int = 0
    close_error: Exception | None = None

    async def close(self) -> None:
        self.closed += 1
        if self.close_error is not None:
            raise self.close_error


def make_runtime() -> tuple[AppRuntime, FakeStore, FakeProvider, list[FakeWorker]]:
    store = FakeStore()
    provider = FakeProvider()
    agent = FakeWorker()
    bus = FakeWorker()
    cache_bus = FakeWorker()
    monitor = FakeWorker()
    memory_sync_worker = FakeWorker()
    runtime = AppRuntime(
        provider=provider,  # type: ignore[arg-type]
        db=store,  # type: ignore[arg-type]
        conversation_service=object(),  # type: ignore[arg-type]
        control_service=object(),  # type: ignore[arg-type]
        approval_service=object(),  # type: ignore[arg-type]
        bus=bus,  # type: ignore[arg-type]
        cache_bus=cache_bus,  # type: ignore[arg-type]
        agent_worker=agent,  # type: ignore[arg-type]
        memory_sync_worker=memory_sync_worker,
        monitor=monitor,  # type: ignore[arg-type]
    )
    return runtime, store, provider, [agent, bus, cache_bus, monitor, memory_sync_worker]


def test_runtime_starts_each_worker_once() -> None:
    asyncio.run(_test_runtime_starts_each_worker_once())


async def _test_runtime_starts_each_worker_once() -> None:
    runtime, _, _, workers = make_runtime()

    await runtime.start()
    first_tasks = list(runtime._tasks or [])
    await runtime.start()

    assert all(worker.started.is_set() for worker in workers)
    assert runtime._tasks == first_tasks
    assert len(first_tasks) == 5

    await runtime.close()


def test_runtime_close_is_idempotent() -> None:
    asyncio.run(_test_runtime_close_is_idempotent())


async def _test_runtime_close_is_idempotent() -> None:
    runtime, store, provider, workers = make_runtime()
    await runtime.start()

    await runtime.close()
    await runtime.close()

    assert store.closed == 1
    assert provider.closed == 1
    assert all(worker.stopped == 1 for worker in workers)
    assert runtime._tasks == []


def test_closed_runtime_cannot_restart() -> None:
    asyncio.run(_test_closed_runtime_cannot_restart())


async def _test_closed_runtime_cannot_restart() -> None:
    runtime, store, provider, _ = make_runtime()
    await runtime.close()

    assert store.closed == 1
    assert provider.closed == 1
    with pytest.raises(RuntimeError, match="already been closed"):
        await runtime.start()


def test_provider_close_failure_does_not_skip_store_close() -> None:
    asyncio.run(_test_provider_close_failure_does_not_skip_store_close())


async def _test_provider_close_failure_does_not_skip_store_close() -> None:
    runtime, store, provider, _ = make_runtime()
    provider.close_error = RuntimeError("provider close failed")

    with pytest.raises(ExceptionGroup, match="closing AppRuntime"):
        await runtime.close()

    assert provider.closed == 1
    assert store.closed == 1
    assert runtime._closed is True
    assert runtime._started is False
    assert runtime._tasks == []
