"""Local queue checks use a temporary ElasticMQ queue for each test."""

import asyncio
import json
import os
import shutil
import ssl
import subprocess
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import boto3
import pytest
from pydantic import HttpUrl, SecretStr

from relayflow.consumer import consume_one
from relayflow.core.config import Settings
from relayflow.core.endpoints import EndpointConfig
from relayflow.core.events import EventInput
from relayflow.core.signatures import SigningKeys, verify_signature
from relayflow.db.deliveries import DeliveryStore
from relayflow.db.endpoints import EndpointStore
from relayflow.db.events import EventStore
from relayflow.db.mongodb import MongoDB
from relayflow.delivery import DeliveryWorker
from relayflow.https import WebhookSender
from relayflow.local_dlq import MAX_RECEIVES, inspect_policy
from relayflow.local_dlq import client as local_client
from relayflow.outbox import OutboxPublisher
from relayflow.queue.sqs import Message, SQSQueue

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


def local_tls(tmp_path: Path, sender: WebhookSender) -> ssl.SSLContext:
    binary = shutil.which("openssl")
    if not binary:
        git = Path(os.getenv("PROGRAMFILES", r"C:\Program Files")) / "Git"
        candidate = git / "usr" / "bin" / "openssl.exe"
        if not candidate.exists():
            pytest.skip("Local HTTPS test requires openssl or Git for Windows")
        binary = str(candidate)
    cert, key, config = (
        tmp_path / name for name in ("cert.pem", "key.pem", "cert.cnf")
    )
    config.write_text(
        "[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=extensions\n"
        "[dn]\nCN=hooks.example.com\n[extensions]\n"
        "subjectAltName=DNS:hooks.example.com\n",
        encoding="ascii",
    )
    subprocess.run(
        [
            binary,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-config",
            str(config),
        ],
        capture_output=True,
        check=True,
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    sender.context.load_verify_locations(cafile=str(cert))
    return context


@pytest.mark.skipif(
    os.getenv("RELAYFLOW_TEST_MONGO") != "1", reason="local MongoDB opt-in"
)
@pytest.mark.asyncio
@pytest.mark.parametrize("transient", [False, True])
async def test_event_to_local_https(
    local_queue: Settings, tmp_path: Path, transient: bool
) -> None:
    sender = WebhookSender()
    tls = local_tls(tmp_path, sender)
    requests: list[tuple[bytes, bytes]] = []

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            length = next(
                int(line.split(b":")[1])
                for line in headers.splitlines()
                if line.lower().startswith(b"content-length:")
            )
            requests.append((headers, await reader.readexactly(length)))
            status = (
                b"503 Unavailable"
                if transient and len(requests) == 1
                else b"204 No Content"
            )
            writer.write(
                b"HTTP/1.1 "
                + status
                + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(handle, "127.0.0.1", 0, ssl=tls) as server:
        local_port = server.sockets[0].getsockname()[1]

        async def dial(
            ip: str, port: int, **kwargs: Any
        ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            assert (ip, port, kwargs["server_hostname"]) == (
                "1.1.1.1",
                443,
                "hooks.example.com",
            )
            return await asyncio.open_connection("127.0.0.1", local_port, **kwargs)

        mongo = MongoDB(local_queue)
        queue = SQSQueue(local_queue)
        try:
            config = EndpointConfig(
                url=HttpUrl("https://hooks.example.com/hook"),
                event_types=["order.paid"],
            )
            keys = SigningKeys(SecretStr("integration-master-key-01234567890123456789"))
            endpoint = await EndpointStore(mongo, "alpha", keys).create(config)
            event = EventInput(type="order.paid", data={"order": 17})
            receipt = await EventStore(mongo, "alpha").publish(event)
            assert await OutboxPublisher(mongo, queue, local_queue).publish_one()
            jobs = DeliveryStore(mongo, signing_keys=keys)
            assert await consume_one(queue, jobs)
            worker = DeliveryWorker(jobs, sender, 5)
            with (
                patch("relayflow.core.destinations.resolve", return_value={"1.1.1.1"}),
                patch("relayflow.https.open_connection", side_effect=dial),
            ):
                with patch("relayflow.core.retries.random.uniform", return_value=0.0):
                    assert await worker.deliver_one()
                if transient:
                    assert await worker.deliver_one()
                    assert requests[0][1] == requests[1][1]
                assert await jobs.schedule(receipt.event_id)
                assert not await worker.deliver_one()
            expected = [503, 204] if transient else [204]
            assert len(requests) == len(expected)
            delivery_id = f"dlv_{receipt.event_id}_{endpoint.endpoint_id}"
            endpoint_doc = await mongo.database.endpoints.find_one(
                {"_id": endpoint.endpoint_id}
            )
            assert endpoint_doc
            raw_key = keys.derive(endpoint.endpoint_id, endpoint_doc["signing_salt"])
            for headers, body in requests:
                assert headers.startswith(b"POST /hook HTTP/1.1\r\n")
                assert b"Host: hooks.example.com\r\n" in headers
                assert f"X-RelayFlow-Delivery: {delivery_id}\r\n".encode() in headers
                timestamp = next(
                    line.split(b": ", 1)[1]
                    for line in headers.splitlines()
                    if line.lower().startswith(b"x-relayflow-timestamp:")
                ).decode()
                supplied_signature = next(
                    line.split(b": ", 1)[1]
                    for line in headers.splitlines()
                    if line.lower().startswith(b"x-relayflow-signature:")
                ).decode()
                assert verify_signature(timestamp, body, raw_key, supplied_signature)
            assert json.loads(body) == {
                "event_id": receipt.event_id,
                **event.model_dump(),
            }
            row = await mongo.database.deliveries.find_one({"_id": delivery_id})
            assert (
                row
                and row["status"] == "delivered"
                and row["attempts"] == len(expected)
            )
            assert [entry["http_status"] for entry in row["history"]] == expected
        finally:
            queue.client.close()
            try:
                await mongo.client.drop_database(local_queue.mongodb_database)
            finally:
                await mongo.close()


@pytest.mark.asyncio
async def test_redrive_poison_reference(local_queue: Settings) -> None:
    # Use only this test's temporary queues. Never inject into the development queue.
    url = local_queue.sqs_queue_url
    name = url.rsplit("/", 1)[-1]
    queue = SQSQueue(local_queue)
    store = MagicMock()
    received: list[Message] = []
    real_receive = queue.receive

    def record_receive() -> Message | None:
        message = real_receive()
        if message:
            received.append(message)
        return message

    with closing(local_client()) as admin, closing(queue.client):
        with pytest.raises(RuntimeError, match="Missing redrive"):
            inspect_policy(admin, name)
        assert inspect_policy(admin, name, configure=True) == 0
        dlq = admin.get_queue_url(QueueName=name + "-dlq")["QueueUrl"]
        try:
            poison = '{"event_id":"invalid"}'
            admin.send_message(QueueUrl=url, MessageBody=poison)
            with patch.object(queue, "receive", side_effect=record_receive):
                for count in range(1, MAX_RECEIVES + 1):
                    assert not await consume_one(queue, store)
                    assert len(received) == count
                    admin.change_message_visibility(
                        QueueUrl=url,
                        ReceiptHandle=received[-1].receipt,
                        VisibilityTimeout=0,
                    )
            store.schedule.assert_not_called()
            # A receive past the limit triggers the emulator's move.
            assert not admin.receive_message(QueueUrl=url, WaitTimeSeconds=1).get(
                "Messages"
            )
            assert inspect_policy(admin, name, configure=True) == 1
            result = admin.receive_message(QueueUrl=dlq, WaitTimeSeconds=2)
            assert [m["Body"] for m in result["Messages"]] == [poison]
        finally:
            admin.delete_queue(QueueUrl=dlq)


def test_local_monitor_reads_queue_attributes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    from contextlib import closing

    from relayflow.local_dlq import SOURCE, client
    from relayflow.monitor import queue_depth

    with closing(client()) as sqs:
        for name in (SOURCE, SOURCE + "-dlq"):
            depth = queue_depth(sqs, name)
            assert set(depth) == {"visible", "in_flight", "delayed"}
            assert all(value >= 0 for value in depth.values())
