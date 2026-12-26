"""Inspect or initialize redrive on the local, in-memory ElasticMQ instance."""

from __future__ import annotations

import argparse
import json
from contextlib import closing
from typing import TYPE_CHECKING

import boto3
from botocore import UNSIGNED
from botocore.config import Config

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient

ENDPOINT = "http://127.0.0.1:9324"
SOURCE = "relayflow-events"
MAX_RECEIVES = 5


def client() -> SQSClient:
    return boto3.client(
        "sqs",
        region_name="us-east-1",
        endpoint_url=ENDPOINT,
        config=Config(
            signature_version=UNSIGNED,
            proxies={},
            connect_timeout=2,
            read_timeout=5,
            retries={"total_max_attempts": 3},
        ),
    )


def inspect_policy(sqs: SQSClient, source: str, *, configure: bool = False) -> int:
    """Return approximate visible DLQ depth. Never receive or delete messages."""
    target = source + "-dlq"
    url = sqs.get_queue_url(QueueName=source)["QueueUrl"]
    attrs = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["RedrivePolicy"])
    existing = attrs.get("Attributes", {}).get("RedrivePolicy")
    if not existing and not configure:
        raise RuntimeError(
            "Missing redrive policy. Run with --configure on local ElasticMQ."
        )
    if not existing:
        sqs.create_queue(QueueName=target)
    dlq = sqs.get_queue_url(QueueName=target)["QueueUrl"]
    info = sqs.get_queue_attributes(
        QueueUrl=dlq, AttributeNames=["QueueArn", "ApproximateNumberOfMessages"]
    )["Attributes"]
    arn = info["QueueArn"]
    if not existing:
        policy = {"deadLetterTargetArn": arn, "maxReceiveCount": MAX_RECEIVES}
        sqs.set_queue_attributes(
            QueueUrl=url, Attributes={"RedrivePolicy": json.dumps(policy)}
        )
        return inspect_policy(sqs, source)
    parsed = json.loads(existing)
    if (
        parsed.get("deadLetterTargetArn") != arn
        or int(parsed.get("maxReceiveCount", 0)) != MAX_RECEIVES
    ):
        raise RuntimeError(
            "Unexpected redrive policy. Existing settings left unchanged."
        )
    return int(info["ApproximateNumberOfMessages"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--configure",
        action="store_true",
        help="Add missing local redrive settings without restarting.",
    )
    args = parser.parse_args()
    with closing(client()) as sqs:
        depth = inspect_policy(sqs, SOURCE, configure=args.configure)
    print(f"{SOURCE} -> {SOURCE}-dlq  maxReceiveCount={MAX_RECEIVES}  visible~{depth}")


if __name__ == "__main__":
    main()
