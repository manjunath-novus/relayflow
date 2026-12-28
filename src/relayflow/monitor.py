"""Read-only local ElasticMQ queue backlog snapshot; never use AWS credentials."""

from __future__ import annotations

import json
from contextlib import closing
from typing import TYPE_CHECKING

from relayflow.local_dlq import SOURCE, client

if TYPE_CHECKING:
    from mypy_boto3_sqs import SQSClient


def queue_depth(sqs: SQSClient, name: str) -> dict[str, int]:
    url = sqs.get_queue_url(QueueName=name)["QueueUrl"]
    attrs = sqs.get_queue_attributes(
        QueueUrl=url,
        AttributeNames=[
            "ApproximateNumberOfMessages",
            "ApproximateNumberOfMessagesNotVisible",
            "ApproximateNumberOfMessagesDelayed",
        ],
    )["Attributes"]
    return {
        "visible": int(attrs["ApproximateNumberOfMessages"]),
        "in_flight": int(attrs["ApproximateNumberOfMessagesNotVisible"]),
        "delayed": int(attrs["ApproximateNumberOfMessagesDelayed"]),
    }


def main() -> None:
    with closing(client()) as sqs:
        snapshot = {name: queue_depth(sqs, name) for name in (SOURCE, SOURCE + "-dlq")}
    print(json.dumps({"local_queue_depth_approximate": snapshot}, indent=2))


if __name__ == "__main__":
    main()
