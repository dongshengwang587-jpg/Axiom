from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_llm_retry_config_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.llm_timeout_seconds == 120.0
    assert settings.llm_max_retries == 2
    assert settings.llm_retry_base_delay_seconds == 1.0
    assert settings.llm_retry_max_delay_seconds == 8.0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("llm_timeout_seconds", 0),
        ("llm_max_retries", -1),
        ("llm_retry_base_delay_seconds", -1),
        ("llm_retry_max_delay_seconds", -1),
    ],
)
def test_llm_retry_config_rejects_invalid_values(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})


def test_llm_retry_config_rejects_max_delay_below_base_delay() -> None:
    with pytest.raises(ValidationError, match="llm_retry_max_delay_seconds"):
        Settings(
            _env_file=None,
            llm_retry_base_delay_seconds=4,
            llm_retry_max_delay_seconds=2,
        )
