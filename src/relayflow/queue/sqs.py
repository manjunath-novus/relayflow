"""Small SQS adapter using the AWS SDK's synchronous client."""

import json
from typing import Any, Protocol, cast

import boto3
from botocore.config import Config

from relayflow.core.config import Settings


class SQSClient(Protocol):
    def send_message(self, *, QueueUrl: str, MessageBody: str) -> dict[str, Any]: ...


class SQSQueue:
    """Send minimal event references to a standard SQS queue."""

    def __init__(self, settings: Settings) -> None:
        if not settings.sqs_queue_url:
            raise ValueError("RELAYFLOW_SQS_QUEUE_URL is required")
        client = boto3.client(
            "sqs",
            region_name=settings.aws_region,
            endpoint_url=settings.sqs_endpoint_url,
            config=Config(
                connect_timeout=3,
                read_timeout=5,
                retries={"mode": "standard", "max_attempts": 3},
            ),
        )
        self.client = cast(SQSClient, client)
        self.queue_url = settings.sqs_queue_url

    def send_event(self, event_id: str) -> None:
        body = json.dumps({"event_id": event_id}, separators=(",", ":"))
        self.client.send_message(QueueUrl=self.queue_url, MessageBody=body)
