"""Tenant-scoped event storage. No HTTP or queue side effects."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from relayflow.core.events import MAX_MATCHES, EventInput, Receipt, StoredEvent
from relayflow.db.mongodb import MongoDB


class FanoutLimit(Exception):
    """Refuse partial subscription snapshots."""


class EventStore:
    def __init__(self, mongo: MongoDB, tenant_id: str) -> None:
        self.db = mongo.database
        self.tenant_id = tenant_id

    async def publish(self, event: EventInput) -> Receipt:
        matches = (
            await self.db.endpoints.find(
                {
                    "tenant_id": self.tenant_id,
                    "active": True,
                    "event_types": event.type,
                },
                {"_id": 1},
            )
            .limit(MAX_MATCHES + 1)
            .to_list()
        )
        if len(matches) > MAX_MATCHES:
            raise FanoutLimit
        event_id = "evt_" + uuid4().hex
        doc: dict[str, Any] = {
            "_id": event_id,
            "tenant_id": self.tenant_id,
            "event_type": event.type,
            "data": event.data,
            "created_at": datetime.now(UTC),
            "endpoint_ids": [row["_id"] for row in matches],
        }
        await self.db.events.insert_one(doc)
        return Receipt(event_id=event_id, matched_count=len(matches))

    async def get(self, event_id: str) -> StoredEvent | None:
        doc = await self.db.events.find_one(
            {"_id": event_id, "tenant_id": self.tenant_id}
        )
        if doc is None:
            return None
        return StoredEvent(
            event_id=doc["_id"],
            type=doc["event_type"],
            data=doc["data"],
            created_at=doc["created_at"].replace(tzinfo=UTC),
            matched_count=len(doc["endpoint_ids"]),
        )
