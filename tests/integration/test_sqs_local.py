"""Local queue checks use a temporary ElasticMQ queue for each test."""

import asyncio
import json
import os
from collections.abc import Iterator
from contextlib import closing
from uuid import uuid4

import boto3
import pytest
from pydantic import SecretStr

from relayflow.consumer import consume_one
from relayflow.core.config import Settings
from relayflow.core.events import EventInput
from relayflow.db.deliveries import DeliveryStore
from relayflow.db.events import EventStore
from relayflow.db.mongodb import MongoDB
from relayflow.outbox import OutboxPublisher
from relayflow.queue.sqs import SQSQueue

pytestmark = pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_SQS") != "1", reason="local SQS opt-in"
)


@pytest.fixture
def local_queue(monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    endpoint = "http://127.0.0.1:9324"
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", boto3.Session())
    with closing(
        boto3.client("sqs", region_name="us-east-1", endpoint_url=endpoint)
    ) as admin:
        url = admin.create_queue(QueueName="relayflow-test-" + uuid4().hex)["QueueUrl"]
        try:
            port = int(os.getenv("RELAYFLOW_TEST_PORT", "27018"))
            uri = f"mongodb://127.0.0.1:{port}/?replicaSet=rs0&directConnection=true"
            yield Settings(
                mongodb_uri=SecretStr(uri),
                mongodb_database="rf_test_" + uuid4().hex,
                sqs_endpoint_url=endpoint,
                sqs_queue_url=url,
                aws_region="us-east-1",
            )
        finally:
            admin.delete_queue(QueueUrl=url)


def receive(settings: Settings) -> str:
    with closing(
        boto3.client(
            "sqs",
            region_name=settings.aws_region,
            endpoint_url=settings.sqs_endpoint_url,
        )
    ) as client:
        response = client.receive_message(
            QueueUrl=settings.sqs_queue_url, MaxNumberOfMessages=1, WaitTimeSeconds=2
        )
        return response["Messages"][0]["Body"]


def test_local_sqs_accepts_and_returns_event_reference(local_queue: Settings) -> None:
    event_id = "evt_" + uuid4().hex
    SQSQueue(local_queue).send_event(event_id)
    assert json.loads(receive(local_queue)) == {"event_id": event_id}


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
@pytest.mark.asyncio
async def test_outbox_to_elasticmq(local_queue: Settings) -> None:
    mongo = MongoDB(local_queue)
    try:
        store = EventStore(mongo, "alpha")
        event = EventInput(type="order.paid", data={"order": 17})
        receipt = await store.publish(event, "order-17")
        publisher = OutboxPublisher(mongo, SQSQueue(local_queue), local_queue)
        assert await publisher.publish_one()
        body = await asyncio.to_thread(receive, local_queue)
        assert json.loads(body) == {"event_id": receipt.event_id}
        row = await mongo.database.outbox.find_one({"_id": receipt.event_id})
        assert row and row["status"] == "published" and row["attempts"] == 1
        assert "lease_token" not in row and "lease_until" not in row
        assert await store.publish(event, "order-17") == receipt
        assert not await publisher.publish_one()
    finally:
        try:
            await mongo.client.drop_database(local_queue.mongodb_database)
        finally:
            await mongo.close()


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
@pytest.mark.asyncio
async def test_consumer_redelivery(local_queue: Settings) -> None:
    mongo = MongoDB(local_queue)
    db = mongo.database
    queue = SQSQueue(local_queue)
    try:
        jobs = DeliveryStore(mongo)
        await jobs.ensure_indexes()
        event_id = "evt_" + uuid4().hex
        await db.events.insert_one(
            {"_id": event_id, "tenant_id": "alpha", "endpoint_ids": ["ep_a", "ep_b"]}
        )
        await asyncio.to_thread(queue.send_event, event_id)
        assert await consume_one(queue, jobs)
        assert await db.deliveries.count_documents({"tenant_id": "alpha"}) == 2
        await db.deliveries.update_one(
            {"endpoint_id": "ep_a"},
            {
                "$set": {"status": "delivered", "attempts": 1},
                "$unset": {"available_at": ""},
            },
        )
        await db.deliveries.delete_one({"endpoint_id": "ep_b"})
        await asyncio.to_thread(queue.send_event, event_id)
        assert await consume_one(queue, jobs)
        assert all(await asyncio.gather(*(jobs.schedule(event_id) for _ in range(4))))
        assert await db.deliveries.count_documents({}) == 2
        assert (
            await db.deliveries.count_documents({"status": "delivered", "attempts": 1})
            == 1
        )
        assert (
            await db.deliveries.count_documents({"status": "pending", "attempts": 0})
            == 1
        )
        empty = "evt_" + uuid4().hex
        await db.events.insert_one(
            {"_id": empty, "tenant_id": "beta", "endpoint_ids": []}
        )
        assert await jobs.schedule(empty)
        assert await db.deliveries.count_documents({"tenant_id": "beta"}) == 0
        assert not await jobs.schedule("evt_missing")
    finally:
        queue.client.close()
        try:
            await mongo.client.drop_database(local_queue.mongodb_database)
        finally:
            await mongo.close()
