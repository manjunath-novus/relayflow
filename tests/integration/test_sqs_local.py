"""Optional end-to-end check against the local ElasticMQ service."""

import json
import os
from uuid import uuid4

import boto3
import pytest

from relayflow.core.config import Settings
from relayflow.queue.sqs import SQSQueue


@pytest.mark.skipif(os.getenv("RELAYFLOW_TEST_SQS") != "1", reason="local SQS opt-in")
def test_local_sqs_accepts_and_returns_event_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    endpoint = os.getenv("RELAYFLOW_SQS_ENDPOINT_URL", "http://127.0.0.1:9324")
    event_id = "evt_" + uuid4().hex
    admin = boto3.client("sqs", region_name="us-east-1", endpoint_url=endpoint)
    queue_url = admin.create_queue(QueueName="relayflow-test-" + uuid4().hex)[
        "QueueUrl"
    ]
    settings = Settings(sqs_endpoint_url=endpoint, sqs_queue_url=queue_url)
    SQSQueue(settings).send_event(event_id)
    try:
        response = admin.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=1)
        assert response["Messages"][0]["Body"] == json.dumps(
            {"event_id": event_id}, separators=(",", ":")
        )
    finally:
        admin.delete_queue(QueueUrl=queue_url)
