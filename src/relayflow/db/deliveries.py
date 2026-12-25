"""Durable work for each endpoint in an event's subscription snapshot."""

from datetime import UTC, datetime

from pymongo import IndexModel, UpdateOne
from pymongo.write_concern import WriteConcern

from relayflow.db.mongodb import MongoDB


class DeliveryStore:
    def __init__(self, mongo: MongoDB) -> None:
        self.db = mongo.database
        self.jobs = self.db.deliveries.with_options(
            write_concern=WriteConcern(w="majority")
        )

    async def ensure_indexes(self) -> list[str]:
        return await self.jobs.create_indexes(
            [
                IndexModel(
                    [("tenant_id", 1), ("event_id", 1), ("_id", 1)],
                    name="tenant_event_deliveries",
                ),
                IndexModel(
                    [("available_at", 1), ("_id", 1)],
                    name="deliveries_due",
                    partialFilterExpression={"available_at": {"$exists": True}},
                ),
            ]
        )

    async def schedule(self, event_id: str) -> bool:
        """Read only trusted routing fields. Repeating a partial bulk write is safe."""
        event = await self.db.events.find_one(
            {"_id": event_id}, {"tenant_id": 1, "endpoint_ids": 1}
        )
        if event is None:
            return False
        now = datetime.now(UTC)
        writes: list[UpdateOne] = []
        for endpoint_id in event["endpoint_ids"]:
            delivery_id = f"dlv_{event_id}_{endpoint_id}"
            writes.append(
                UpdateOne(
                    {"_id": delivery_id},
                    {
                        "$setOnInsert": {
                            "tenant_id": event["tenant_id"],
                            "event_id": event_id,
                            "endpoint_id": endpoint_id,
                            "status": "pending",
                            "attempts": 0,
                            "created_at": now,
                            "available_at": now,
                        }
                    },
                    upsert=True,
                )
            )
        if writes:
            await self.jobs.bulk_write(writes, ordered=False)
        return True
