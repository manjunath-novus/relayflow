"""Small SQS adapter using the AWS SDK's synchronous client."""

import json
from dataclasses import dataclass

import boto3
from botocore.config import Config

from relayflow.core.config import Settings


@dataclass(frozen=True)
class Message:
    body: str
    receipt: str


class SQSQueue:
    """Exchange minimal event references to a standard SQS queue."""

    def __init__(self, settings: Settings) -> None:
        if not settings.sqs_queue_url:
            raise ValueError("RELAYFLOW_SQS_QUEUE_URL is required")
        self.client = boto3.client(
            "sqs",
            region_name=settings.aws_region,
            endpoint_url=settings.sqs_endpoint_url,
            config=Config(
                connect_timeout=3,
                read_timeout=5,
                retries={"mode": "standard", "max_attempts": 3},
            ),
        )
        self.queue_url = settings.sqs_queue_url

    def send_event(self, event_id: str) -> None:
        body = json.dumps({"event_id": event_id}, separators=(",", ":"))
        self.client.send_message(QueueUrl=self.queue_url, MessageBody=body)

    def receive(self) -> Message | None:
        result = self.client.receive_message(
            QueueUrl=self.queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=3,
            VisibilityTimeout=30,
        )
        messages = result.get("Messages")
        if not messages:
            return None
        return Message(messages[0]["Body"], messages[0]["ReceiptHandle"])

    def delete(self, receipt: str) -> None:
        self.client.delete_message(QueueUrl=self.queue_url, ReceiptHandle=receipt)
