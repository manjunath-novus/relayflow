"""Offline deployment contracts: no credentials or cloud provisioning."""

import json
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]


def load_template(name: str) -> dict[str, Any]:
    path = ROOT / "infra" / "aws" / (name + ".json")
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def test_queue_contract_and_scoped_redrive() -> None:
    resources = load_template("foundation")["Resources"]
    source = resources["EventQueue"]["Properties"]
    dlq = resources["DeadLetterQueue"]["Properties"]
    for queue in (source, dlq):
        assert queue["SqsManagedSseEnabled"] is True
        assert queue.get("FifoQueue", False) is False
    assert source["VisibilityTimeout"] == 30
    assert source["ReceiveMessageWaitTimeSeconds"] == 3
    assert source["RedrivePolicy"] == {
        "deadLetterTargetArn": {"Fn::GetAtt": ["DeadLetterQueue", "Arn"]},
        "maxReceiveCount": 5,
    }
    assert dlq["MessageRetentionPeriod"] > source["MessageRetentionPeriod"]
    allow = dlq["RedriveAllowPolicy"]
    assert allow["redrivePermission"] == "byQueue"
    assert allow["sourceQueueArns"] == [
        {
            "Fn::Sub": (
                "arn:${AWS::Partition}:sqs:${AWS::Region}:"
                "${AWS::AccountId}:${NamePrefix}-events"
            )
        }
    ]


def test_secure_transport_policy_and_encrypted_immutable_registry() -> None:
    resources = load_template("foundation")["Resources"]
    policy = resources["QueueTransportPolicy"]["Properties"]
    assert policy["Queues"] == [{"Ref": "EventQueue"}, {"Ref": "DeadLetterQueue"}]
    [deny] = policy["PolicyDocument"]["Statement"]
    assert deny["Effect"] == "Deny"
    assert deny["Condition"]["Bool"]["aws:SecureTransport"] == "false"
    assert deny["Resource"] == [
        {"Fn::GetAtt": ["EventQueue", "Arn"]},
        {"Fn::GetAtt": ["DeadLetterQueue", "Arn"]},
    ]
    repo = resources["Repository"]["Properties"]
    assert repo["ImageTagMutability"] == "IMMUTABLE"
    assert repo["ImageScanningConfiguration"]["ScanOnPush"] is True
    assert repo["EncryptionConfiguration"]["EncryptionType"] == "AES256"
    assert repo["EmptyOnDelete"] is False
    assert resources["LogGroup"]["Properties"]["RetentionInDays"] == 14


def test_exports_are_stack_scoped() -> None:
    outputs = load_template("foundation")["Outputs"]
    assert set(outputs) == {
        "EventQueueUrl",
        "EventQueueArn",
        "EventQueueName",
        "DeadLetterQueueName",
        "RepositoryUri",
        "RepositoryArn",
        "LogGroupName",
    }
    for name, output in outputs.items():
        assert output["Export"]["Name"] == {"Fn::Sub": "${AWS::StackName}-" + name}
