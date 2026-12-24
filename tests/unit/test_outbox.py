"""Outbox claims, send acknowledgements and rescheduling."""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from relayflow.core.config import Settings
from relayflow.outbox import OutboxPublisher


@pytest.mark.asyncio
async def test_publish_marks_record_after_queue_accepts() -> None:
    mongo = MagicMock()
    queue = MagicMock()
    row = {"_id": "evt_1", "event_id": "evt_1", "attempts": 1}
    mongo.database.outbox.find_one_and_update = AsyncMock(return_value=row)
    mongo.database.outbox.update_one = AsyncMock()
    publisher = OutboxPublisher(mongo, queue, Settings())

    assert await publisher.publish_one() is True

    queue.send_event.assert_called_once_with("evt_1")
    update = mongo.database.outbox.update_one.await_args
    assert update.args[0]["_id"] == "evt_1"
    assert isinstance(update.args[0]["lease_token"], str)
    assert update.args[1]["$set"]["status"] == "published"
    assert isinstance(update.args[1]["$set"]["published_at"], datetime)


@pytest.mark.asyncio
async def test_publish_reschedules_failed_queue_send() -> None:
    mongo = MagicMock()
    queue = MagicMock()
    queue.send_event.side_effect = RuntimeError("private queue detail")
    mongo.database.outbox.find_one_and_update = AsyncMock(
        return_value={"_id": "evt_2", "event_id": "evt_2", "attempts": 2}
    )
    mongo.database.outbox.update_one = AsyncMock()
    publisher = OutboxPublisher(mongo, queue, Settings())

    assert await publisher.publish_one() is True

    update = mongo.database.outbox.update_one.await_args
    assert update.args[1]["$set"]["status"] == "pending"
    assert update.args[1]["$set"]["last_error"] == "RuntimeError"
    assert update.args[1]["$unset"] == {"lease_token": "", "lease_until": ""}
    assert "private queue detail" not in str(update.args[1])


@pytest.mark.asyncio
async def test_publish_returns_false_when_no_record_is_due() -> None:
    mongo = MagicMock()
    queue = MagicMock()
    mongo.database.outbox.find_one_and_update = AsyncMock(return_value=None)
    publisher = OutboxPublisher(mongo, queue, Settings())

    assert await publisher.publish_one() is False

    queue.send_event.assert_not_called()
