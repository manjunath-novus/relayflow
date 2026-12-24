"""Concurrent requests use independent stores against the same real collection."""

import asyncio
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from pydantic import SecretStr
from pymongo.errors import DuplicateKeyError

from relayflow.core.config import Settings
from relayflow.core.events import EventInput
from relayflow.db.events import EventStore, IdempotencyConflict
from relayflow.db.mongodb import MongoDB


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
@pytest.mark.asyncio
async def test_concurrent_publish() -> None:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    mongo = MongoDB(Settings(mongodb_uri=SecretStr(uri), mongodb_database=name))
    db = mongo.database
    try:
        await mongo.ensure_event_index()
        indexes = await db.events.index_information()
        assert indexes["tenant_event_idempotency"]["unique"]
        event = EventInput(type="order.paid", data={"id": 7})
        key = "client:7"
        results = await asyncio.gather(
            *(EventStore(mongo, "alpha").publish(event, key) for _ in range(12))
        )
        assert len({r.event_id for r in results}) == 1
        assert await db.events.count_documents({}) == 1
        assert await db.outbox.count_documents({}) == 1
        await db.endpoints.insert_one(
            {
                "tenant_id": "alpha",
                "_id": "ep_new",
                "active": True,
                "event_types": [event.type],
            }
        )
        store = EventStore(mongo, "alpha")
        assert (await store.publish(event, key)).matched_count == 0
        with pytest.raises(IdempotencyConflict):
            await store.publish(
                EventInput(type="order.cancelled", data=event.data), key
            )
        other = await EventStore(mongo, "beta").publish(event, key)
        assert other.event_id != results[0].event_id
        unkeyed = await asyncio.gather(store.publish(event), store.publish(event))
        assert unkeyed[0].event_id != unkeyed[1].event_id
        assert unkeyed[0].matched_count == 1
        assert await db.events.count_documents({}) == 4
        assert await db.outbox.count_documents({}) == 4
    finally:
        try:
            await mongo.client.drop_database(name)
        finally:
            await mongo.close()


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
@pytest.mark.asyncio
async def test_event_insert_failure_rolls_back_outbox() -> None:
    name = "rf_test_" + uuid4().hex
    port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
    uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
    mongo = MongoDB(Settings(mongodb_uri=SecretStr(uri), mongodb_database=name))
    event_id = "evt_" + uuid4().hex
    try:
        await mongo.database.events.insert_one(
            {
                "_id": event_id,
                "tenant_id": "alpha",
                "event_type": "order.paid",
                "data": {},
                "created_at": datetime.now(UTC),
                "endpoint_ids": [],
            }
        )
        with (
            patch(
                "relayflow.db.events.uuid4",
                return_value=SimpleNamespace(hex=event_id[4:]),
            ),
            pytest.raises(DuplicateKeyError),
        ):
            await EventStore(mongo, "alpha").publish(
                EventInput(type="order.paid", data={})
            )
        assert await mongo.database.outbox.count_documents({"_id": event_id}) == 0
    finally:
        try:
            await mongo.client.drop_database(name)
        finally:
            await mongo.close()
