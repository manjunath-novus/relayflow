from unittest.mock import patch

import pytest
from pydantic import ValidationError

from relayflow.core.config import Settings
from relayflow.core.deliveries import Outcome
from relayflow.core.retries import RetryPolicy, retryable


@pytest.mark.parametrize("code", [408, 429, 500, 502, 503, 504])
def test_temporary_response(code: int) -> None:
    assert retryable(Outcome("failed", code, "http"))


@pytest.mark.parametrize("code", [301, 400, 401, 403, 404, 410, 501, 505])
def test_terminal_response(code: int) -> None:
    assert not retryable(Outcome("failed", code, "http"))


def test_only_transient_transport_errors() -> None:
    for reason in ("timeout", "dns", "transport"):
        assert retryable(Outcome("failed", reason=reason))
    for result in [
        Outcome("delivered", 204),
        Outcome("skipped", reason="unsafe_destination"),
        Outcome("failed", reason="certificate"),
    ]:
        assert not retryable(result)


def test_full_jitter_and_cap() -> None:
    policy = RetryPolicy(base_seconds=2, cap_seconds=7)
    for attempt, bound in enumerate((2, 4, 7, 7), start=1):
        with patch(
            "relayflow.core.retries.random.uniform", return_value=0.25
        ) as sample:
            assert policy.delay(attempt) == 0.25
            sample.assert_called_once_with(0, bound)


def test_settings_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELAYFLOW_DELIVERY_RETRY__MAX_ATTEMPTS", "3")
    assert Settings().delivery_retry.max_attempts == 3


@pytest.mark.parametrize(
    "values",
    [
        {"max_attempts": 0},
        {"max_attempts": 11},
        {"base_seconds": 0},
        {"base_seconds": 6, "cap_seconds": 5},
    ],
)
def test_invalid_limits(values: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        RetryPolicy.model_validate(values)
