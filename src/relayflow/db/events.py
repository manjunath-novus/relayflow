"""Tenant-scoped event storage. No HTTP or queue side effects."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from relayflow.core.events import (
    MAX_MATCHES,
    EventInput,
    EventSummary,
    Receipt,
    StoredEvent,
    fingerprint,
)
from relayflow.db.mongodb import MongoDB


class FanoutLimit(Exception):
    """Refuse partial subscription snapshots."""


class IdempotencyConflict(Exception):
    """The tenant already used this key with a different event."""


class EventStore:
    def __init__(self, mongo: MongoDB, tenant_id: str) -> None:
        self.mongo = mongo
        self.db = mongo.database
        self.tenant_id = tenant_id

    async def _previous(self, key: str, signature: str) -> Receipt | None:
        doc = await self.db.events.find_one(
            {"tenant_id": self.tenant_id, "idempotency_key": key},
            {"fingerprint": 1, "endpoint_ids": 1},
        )
        if doc is None:
            return None
        if doc["fingerprint"] != signature:
            raise IdempotencyConflict
        return Receipt(event_id=doc["_id"], matched_count=len(doc["endpoint_ids"]))

    async def publish(self, event: EventInput, key: str | None = None) -> Receipt:
        signature = ""
        if key is not None:
            await self.mongo.ensure_event_index()
            signature = fingerprint(event)
            previous = await self._previous(key, signature)
            if previous:
                return previous
        matches = (
            await self.db.endpoints.find(
                {
                    "tenant_id": self.tenant_id,
                    "active": True,
                    "event_types": event.type,
                },
                {"_id": 1, "revision": 1},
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
            "endpoint_revisions": {
                row["_id"]: row["revision"] for row in matches if "revision" in row
            },
        }
        if key is not None:
            doc.update(idempotency_key=key, fingerprint=signature)
        outbox_doc: dict[str, Any] = {
            "_id": event_id,
            "event_id": event_id,
            "tenant_id": self.tenant_id,
            "status": "pending",
            "attempts": 0,
            "created_at": doc["created_at"],
            "available_at": doc["created_at"],
        }

        async def insert_documents(session: Any) -> None:
            await self.db.outbox.insert_one(outbox_doc, session=session)
            await self.db.events.insert_one(doc, session=session)

        try:
            async with self.mongo.client.start_session() as session:
                await session.with_transaction(insert_documents)
        except DuplicateKeyError:
            # Two requests can both miss the first lookup. MongoDB chooses the winner.
            if key is not None:
                winner = await self._previous(key, signature)
                if winner:
                    return winner
            raise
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

    async def recent(self, limit: int) -> list[EventSummary]:
        """Bound the event window before grouping the tenant's delivery jobs."""
        rows = await (
            self.db.events.find(
                {"tenant_id": self.tenant_id},
                {
                    "event_type": 1,
                    "created_at": 1,
                    "matches": {"$size": "$endpoint_ids"},
                },
            )
            .sort([("created_at", -1), ("_id", -1)])
            .limit(limit)
            .to_list()
        )
        if not rows:
            return []
        counts: dict[str, dict[str, int]] = {row["_id"]: {} for row in rows}
        grouped = await self.db.deliveries.aggregate(
            [
                {
                    "$match": {
                        "tenant_id": self.tenant_id,
                        "event_id": {"$in": list(counts)},
                    }
                },
                {
                    "$group": {
                        "_id": {"event": "$event_id", "state": "$status"},
                        "total": {"$sum": 1},
                    }
                },
            ]
        )
        async for group in grouped:
            key = group["_id"]
            counts[key["event"]][key["state"]] = group["total"]
        return [
            EventSummary(
                event_id=row["_id"],
                type=row["event_type"],
                created_at=row["created_at"].replace(tzinfo=UTC),
                matched_count=row["matches"],
                deliveries=counts[row["_id"]],
            )
            for row in rows
        ]
