from __future__ import annotations

from typing import Any

import app.bootstrap as bootstrap


def test_create_app_assembles_runtime_in_order(monkeypatch: Any) -> None:
    """Smoke-test the public bootstrap entry point without external services."""
    infra = object()
    domain = object()
    runtime = object()
    calls: list[tuple[str, tuple[object, ...]]] = []

    def fake_build_infra() -> object:
        calls.append(("build_infra", ()))
        return infra

    def fake_build_domain(actual_infra: object) -> object:
        calls.append(("build_domain", (actual_infra,)))
        return domain

    def fake_build_app(actual_infra: object, actual_domain: object) -> object:
        calls.append(("build_app", (actual_infra, actual_domain)))
        return runtime

    monkeypatch.setattr(bootstrap, "build_infra", fake_build_infra)
    monkeypatch.setattr(bootstrap, "build_domain", fake_build_domain)
    monkeypatch.setattr(bootstrap, "build_app", fake_build_app)

    result = bootstrap.create_app()

    assert result is runtime

    # 验证调用顺序是否如设想一致
    assert calls == [
        ("build_infra", ()),
        ("build_domain", (infra,)),
        ("build_app", (infra, domain)),
    ]
