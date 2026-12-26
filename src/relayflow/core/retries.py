"""Retry decisions for webhook POSTs, independent of queue redelivery."""

import random
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from relayflow.core.deliveries import Outcome


class RetryPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_attempts: int = Field(default=5, ge=1, le=10)
    base_seconds: int = Field(default=5, ge=1, le=3600)
    cap_seconds: int = Field(default=60, ge=1, le=3600)

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.cap_seconds < self.base_seconds:
            raise ValueError("Retry cap must be at least the base delay")
        return self

    def delay(self, attempt: int) -> float:
        """Full jitter. The initial send counts as attempt one."""
        ceiling = min(self.cap_seconds, self.base_seconds * 2 ** (attempt - 1))
        return random.uniform(0, ceiling)


def retryable(outcome: Outcome) -> bool:
    if outcome.status != "failed":
        return False
    if outcome.reason == "http":
        return outcome.http_status in {408, 429, 500, 502, 503, 504}
    return outcome.reason in {"timeout", "dns", "transport"}
