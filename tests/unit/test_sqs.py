"""SQS adapter request shape."""

from typing import cast

from botocore.client import BaseClient
from botocore.stub import Stubber
from pytest import MonkeyPatch

from relayflow.core.config import Settings
from relayflow.queue.sqs import SQSQueue


def test_sqs_adapter_sends_event_reference(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    settings = Settings(
        sqs_endpoint_url="http://localhost:9324",
        sqs_queue_url="http://localhost:9324/000000000000/relayflow-events",
    )
    queue = SQSQueue(settings)
    with Stubber(cast(BaseClient, queue.client)) as stubber:
        stubber.add_response(
            "send_message",
            {"MessageId": "message-1", "MD5OfMessageBody": "0" * 32},
            {
                "QueueUrl": settings.sqs_queue_url,
                "MessageBody": '{"event_id":"evt_1"}',
            },
        )
        queue.send_event("evt_1")
