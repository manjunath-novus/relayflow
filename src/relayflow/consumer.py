"""Expand an SQS event reference into durable per-endpoint work."""

import asyncio
import logging
from typing import Protocol

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pymongo.errors import PyMongoError

from relayflow.core.config import get_settings
from relayflow.core.telemetry import configure, emit
from relayflow.db.deliveries import DeliveryStore
from relayflow.db.mongodb import MongoDB
from relayflow.queue.sqs import Message, SQSQueue

log = logging.getLogger(__name__)


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(pattern=r"^evt_[0-9a-f]{32}$")


class Inbox(Protocol):
    def receive(self) -> Message | None: ...
    def delete(self, receipt: str) -> None: ...


async def consume_one(inbox: Inbox, store: DeliveryStore) -> bool:
    message = await asyncio.to_thread(inbox.receive)
    if message is None:
        return False
    try:
        reference = Reference.model_validate_json(message.body)
    except ValidationError:
        emit(
            "consumer",
            "invalid_reference",
            {"QueueInvalidReferenceCount": (1, "Count")},
        )
        return False
    # Only short database work runs inside the 30-second visibility window.
    async with asyncio.timeout(15):
        found = await store.schedule(reference.event_id)
    if not found:
        emit("consumer", "missing_event", {"QueueMissingEventCount": (1, "Count")})
        return False
    await asyncio.to_thread(inbox.delete, message.receipt)
    emit("consumer", "queue_acknowledged", {"QueueAcknowledgedCount": (1, "Count")})
    return True


async def main() -> None:
    settings = get_settings()
    configure(settings.environment)
    queue = SQSQueue(settings)
    mongo = MongoDB(settings)
    try:
        store = DeliveryStore(mongo)
        await store.ensure_indexes()
        while True:
            try:
                await consume_one(queue, store)
            except (PyMongoError, BotoCoreError, ClientError, TimeoutError) as exc:
                log.warning("Consumer operation failed (%s)", type(exc).__name__)
                await asyncio.sleep(2)
    finally:
        queue.client.close()
        await mongo.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
