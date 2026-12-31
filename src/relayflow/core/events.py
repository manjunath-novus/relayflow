"""Event contracts and bounded JSON validation."""

import hashlib
import json
import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from relayflow.core.endpoints import EventName

MAX_BYTES = 65536
MAX_MATCHES = 1000


class EventInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: EventName
    data: dict[str, Any]


class Receipt(BaseModel):
    event_id: str
    status: Literal["accepted"] = "accepted"
    matched_count: int


class StoredEvent(Receipt, EventInput):
    created_at: datetime


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def _validate(value: Any, depth: int = 0) -> None:
    if depth > 32:
        raise ValueError("Too deeply nested")
    if isinstance(value, dict):
        for key, item in value.items():
            if "\x00" in key or "." in key or key.startswith("$"):
                raise ValueError("Unsupported document field")
            _validate(item, depth + 1)
    elif isinstance(value, list):
        for element in value:
            _validate(element, depth + 1)
    elif isinstance(value, int) and not -(2**63) <= value < 2**63:
        raise ValueError("Integer out of range")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Non-finite number")


def decode_event(raw: bytes) -> EventInput:
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    _validate(obj)
    # Reject unpaired surrogate escapes before reaching the BSON encoder.
    json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return EventInput.model_validate(obj)


def fingerprint(event: EventInput) -> str:
    """Ignore JSON formatting and object order, preserve array order."""
    encoded = json.dumps(
        event.model_dump(),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class EventSummary(Receipt):
    """Activity metadata. Payload and idempotency key stay out of the feed."""

    type: str
    created_at: datetime
    deliveries: dict[str, int]
