"""Public status fields and the internal delivery lease."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

FinalState = Literal["delivered", "failed", "skipped"]


@dataclass(frozen=True)
class Claim:
    delivery_id: str
    tenant_id: str
    event_id: str
    endpoint_id: str
    token: str
    attempt: int
    started_at: datetime


@dataclass(frozen=True)
class Outcome:
    status: FinalState
    http_status: int | None = None
    reason: str | None = None


class DeliveryView(BaseModel):
    delivery_id: str
    endpoint_id: str
    status: Literal["pending", "sending", "retrying", "delivered", "failed", "skipped"]
    attempts: int
    next_retry_at: datetime | None = None
    exhausted: bool = False
    http_status: int | None = None
    reason: str | None = None
    finished_at: datetime | None = None


class DeliveryPage(BaseModel):
    items: list[DeliveryView]
    next_cursor: str | None


class AttemptView(BaseModel):
    # Day 7 stored a result and finish time without a claim number or start.
    attempt: int | None = None
    started_at: datetime | None = None
    finished_at: datetime
    status: FinalState
    http_status: int | None = None
    reason: str | None = None
    next_retry_at: datetime | None = None


class AttemptHistory(BaseModel):
    delivery_id: str
    attempts: int
    exhausted: bool
    items: list[AttemptView]
