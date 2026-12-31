"""Run explicitly during setup, so database outages do not block API startup."""

import asyncio

from pymongo import IndexModel

from relayflow.core.config import get_settings
from relayflow.db.deliveries import DeliveryStore
from relayflow.db.mongodb import MongoDB


async def ensure_indexes(mongo: MongoDB) -> list[str]:
    prefix = [("tenant_id", 1), ("active", 1)]
    endpoint_indexes = await mongo.database.endpoints.create_indexes(
        [
            IndexModel([*prefix, ("_id", 1)], name="tenant_endpoint_page"),
            IndexModel(
                [*prefix, ("event_types", 1), ("_id", 1)], name="tenant_event_page"
            ),
        ]
    )
    outbox_indexes = await mongo.database.outbox.create_indexes(
        [
            IndexModel(
                [("status", 1), ("available_at", 1), ("created_at", 1)],
                name="outbox_pending_schedule",
            )
        ]
    )
    recent = await mongo.database.events.create_index(
        [("tenant_id", 1), ("created_at", -1), ("_id", -1)],
        name="tenant_recent_events",
    )
    return [*endpoint_indexes, *outbox_indexes, recent]


async def main() -> None:
    mongo = MongoDB(get_settings())
    try:
        print(
            "Indexes ready",
            *await ensure_indexes(mongo),
            await mongo.ensure_event_index(),
            await mongo.ensure_rate_limit_index(),
            *await DeliveryStore(mongo).ensure_indexes(),
        )
    finally:
        await mongo.close()


if __name__ == "__main__":
    asyncio.run(main())
