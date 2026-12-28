"""Tests for application configuration."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import ValidationError

from relayflow.core.config import Settings, get_settings


@pytest.fixture(autouse=True)
def isolate_settings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[None]:
    """Isolate configuration tests from local environment settings."""
    monkeypatch.chdir(tmp_path)

    for variable in (
        "RELAYFLOW_APP_NAME",
        "RELAYFLOW_ENVIRONMENT",
        "RELAYFLOW_LOG_LEVEL",
    ):
        monkeypatch.delenv(variable, raising=False)

    get_settings.cache_clear()

    yield

    get_settings.cache_clear()


def test_default_settings() -> None:
    settings = Settings()

    assert settings.app_name == "RelayFlow"
    assert settings.environment == "development"
    assert settings.log_level == "INFO"
    assert settings.webhook_master_key is None


def test_blank_webhook_master_key_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELAYFLOW_WEBHOOK_MASTER_KEY", "")
    assert Settings().webhook_master_key is None


def test_short_webhook_master_key_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELAYFLOW_WEBHOOK_MASTER_KEY", "too-short")
    with pytest.raises(ValidationError):
        Settings()


def test_example_env_loads(tmp_path: Path) -> None:
    example = Path(__file__).resolve().parents[2] / ".env.example"
    (tmp_path / ".env").write_bytes(example.read_bytes())
    assert Settings().app_name == "RelayFlow"


def test_environment_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RELAYFLOW_ENVIRONMENT", "testing")

    settings = Settings()

    assert settings.environment == "testing"


def test_invalid_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RELAYFLOW_ENVIRONMENT", "invalid")

    with pytest.raises(ValidationError):
        Settings()


def test_invalid_log_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RELAYFLOW_LOG_LEVEL", "INVALID")

    with pytest.raises(ValidationError):
        Settings()


def test_settings_are_cached() -> None:
    first = get_settings()
    second = get_settings()

    assert first is second
