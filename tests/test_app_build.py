from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import app.bootstrap.app as app_module
from app.bootstrap.app import build_app


class FakeCacheBus:
    def __init__(self) -> None:
        self.handler: object | None = None

    def set_handler(self, handler: object) -> None:
        self.handler = handler


def test_build_app_injects_llm_retry_settings(monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}
    provider = object()
    cache_bus = FakeCacheBus()

    def fake_reasoner(**kwargs: Any) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(app_module, "Reasoner", fake_reasoner)
    monkeypatch.setattr(app_module, "Action", lambda **kwargs: object())
    monkeypatch.setattr(app_module, "AgentExecutor", lambda **kwargs: object())
    monkeypatch.setattr(app_module, "MemoryDecisionHandler", lambda *args, **kwargs: object())
    monkeypatch.setattr(app_module, "make_cache_handler", lambda *args, **kwargs: object())
    monkeypatch.setattr(app_module, "AgentWorker", lambda **kwargs: object())
    monkeypatch.setattr(app_module, "TrainingMonitor", lambda **kwargs: object())
    monkeypatch.setattr(app_module, "MemorySyncWorker", lambda *args, **kwargs: object())

    settings = SimpleNamespace(
        llm_timeout_seconds=45.0,
        llm_max_retries=4,
        llm_retry_base_delay_seconds=0.5,
        llm_retry_max_delay_seconds=6.0,
        model="test-model",
        light_model=None,
        max_iterations=7,
        max_tokens=1024,
        dimension=256,
        monitor_interval_seconds=5,
        monitor_cooldown_seconds=15,
        monitor_severity="critical",
        monitor_last_n=30,
        monitor_channel="monitor",
    )
    store = SimpleNamespace(experiment=object(), metrics=object())
    infra = SimpleNamespace(
        settings=settings,
        store=store,
        bus=object(),
        cache_bus=cache_bus,
    )
    domain = SimpleNamespace(
        provider=provider,
        tools=object(),
        context=object(),
        task_router=object(),
        memory_service=object(),
        memory_retry_service=object(),
        conversation_service=object(),
        control_service=object(),
        approval_service=object(),
    )

    runtime = build_app(infra, domain)  # type: ignore[arg-type]

    assert captured == {
        "provider": provider,
        "tools": domain.tools,
        "timeout": 45.0,
        "max_retries": 4,
        "retry_base_delay": 0.5,
        "retry_max_delay": 6.0,
    }
    assert runtime.provider is provider
    assert cache_bus.handler is not None
