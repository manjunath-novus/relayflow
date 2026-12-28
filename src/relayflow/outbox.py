"""Lease and publish committed event outbox records to SQS."""

import asyncio
import logging
import random
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import uuid4

from pymongo import ReturnDocument

from relayflow.core.config import Settings
from relayflow.core.telemetry import configure, emit
from relayflow.db.mongodb import MongoDB

logger = logging.getLogger(__name__)


class EventQueue(Protocol):
    def send_event(self, event_id: str) -> None: ...


class OutboxPublisher:
    """Claim one due outbox row, send it, then record the outcome."""

    def __init__(self, mongo: MongoDB, queue: EventQueue, settings: Settings) -> None:
        self.collection = mongo.database.outbox
        self.queue = queue
        self.lease_seconds = settings.outbox_lease_seconds

    async def publish_one(self) -> bool:
        now = datetime.now(UTC)
        token = uuid4().hex
        row = await self.collection.find_one_and_update(
            {
                "$or": [
                    {"status": "pending", "available_at": {"$lte": now}},
                    {"status": "publishing", "lease_until": {"$lte": now}},
                ]
            },
            {
                "$set": {
                    "status": "publishing",
                    "lease_token": token,
                    "lease_until": now + timedelta(seconds=self.lease_seconds),
                },
                "$inc": {"attempts": 1},
            },
            sort=[("available_at", 1), ("created_at", 1)],
            return_document=ReturnDocument.AFTER,
        )
        if row is None:
            return False

        event_id = str(row["event_id"])
        try:
            await asyncio.to_thread(self.queue.send_event, event_id)
        except Exception as error:
            attempts = int(row["attempts"])
            delay = min(2 ** min(attempts, 8), 300) * random.uniform(0.8, 1.2)
            result = await self.collection.update_one(
                {"_id": row["_id"], "lease_token": token},
                {
                    "$set": {
                        "status": "pending",
                        "available_at": datetime.now(UTC) + timedelta(seconds=delay),
                        "last_error": type(error).__name__,
                    },
                    "$unset": {"lease_token": "", "lease_until": ""},
                },
            )
            if result.matched_count == 1:
                emit(
                    "outbox",
                    "send_failed",
                    {"OutboxSendFailureCount": (1, "Count")},
                    error_type=type(error).__name__,
                )
            else:
                logger.warning("Outbox send failed after lease changed")
            return True

        result = await self.collection.update_one(
            {"_id": row["_id"], "lease_token": token},
            {
                "$set": {"status": "published", "published_at": datetime.now(UTC)},
                "$unset": {"lease_token": "", "lease_until": "", "last_error": ""},
            },
        )
        if result.matched_count == 1:
            emit("outbox", "published", {"OutboxPublishedCount": (1, "Count")})
        return True

    async def run(self, settings: Settings) -> None:
        while True:
            if not await self.publish_one():
                await asyncio.sleep(settings.outbox_poll_interval_seconds)


async def main() -> None:
    from relayflow.core.config import get_settings
    from relayflow.queue.sqs import SQSQueue

    settings = get_settings()
    configure(settings.environment)
    mongo = MongoDB(settings)
    publisher = OutboxPublisher(mongo, SQSQueue(settings), settings)
    try:
        await publisher.run(settings)
    finally:
        await mongo.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
