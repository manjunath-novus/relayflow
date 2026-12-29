"""Offline checks linking the AWS deployment to actual RelayFlow contracts."""

import json
import re
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]


def load(name: str) -> dict[str, Any]:
    path = ROOT / "infra" / "aws" / (name + ".json")
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def imported(key: str) -> dict[str, Any]:
    return {"Fn::ImportValue": {"Fn::Sub": "${FoundationStackName}-" + key}}


def test_private_digest_pinned_fargate_services() -> None:
    template = load("runtime")
    resources = template["Resources"]
    modules = {
        "Api": None,
        "Outbox": "outbox",
        "Consumer": "consumer",
        "Delivery": "delivery",
    }
    for name, module in modules.items():
        task = resources[name + "TaskDefinition"]["Properties"]
        service = resources[name + "Service"]["Properties"]
        [container] = task["ContainerDefinitions"]
        assert task["RequiresCompatibilities"] == ["FARGATE"]
        assert task["NetworkMode"] == "awsvpc"
        assert (task["Cpu"], task["Memory"]) == ("256", "512")
        assert container["Image"] == {
            "Fn::Join": ["@", [imported("RepositoryUri"), {"Ref": "ImageDigest"}]]
        }
        if module:
            assert container["Command"] == ["python", "-m", "relayflow." + module]
            assert "PortMappings" not in container
            assert "LoadBalancers" not in service
        else:
            assert container["PortMappings"][0]["ContainerPort"] == 8000
        assert service["DesiredCount"] == {"Ref": name + "Count"}
        assert template["Parameters"][name + "Count"]["Default"] == 0
        assert (
            service["NetworkConfiguration"]["AwsvpcConfiguration"]["AssignPublicIp"]
            == "DISABLED"
        )
        assert service["NetworkConfiguration"]["AwsvpcConfiguration"]["Subnets"] == {
            "Ref": "PrivateSubnets"
        }
        assert service["DeploymentConfiguration"]["DeploymentCircuitBreaker"] == {
            "Enable": True,
            "Rollback": True,
        }


def test_tasks_receive_only_required_secrets_and_queue_configuration() -> None:
    resources = load("runtime")["Resources"]
    for name in ("Api", "Outbox", "Consumer", "Delivery", "Index"):
        task = resources[name + "TaskDefinition"]["Properties"]
        [container] = task["ContainerDefinitions"]
        secrets = {s["Name"]: s["ValueFrom"] for s in container["Secrets"]}
        env = {e["Name"]: e["Value"] for e in container["Environment"]}
        assert secrets["RELAYFLOW_MONGODB_URI"] == {"Ref": "MongoUriSecretArn"}
        if name in ("Api", "Delivery"):
            assert secrets["RELAYFLOW_WEBHOOK_MASTER_KEY"] == {
                "Ref": "WebhookKeySecretArn"
            }
        else:
            assert set(secrets) == {"RELAYFLOW_MONGODB_URI"}
        assert env["RELAYFLOW_ENVIRONMENT"] == "production"
        assert "RELAYFLOW_SQS_ENDPOINT_URL" not in env
        assert "AWS_ACCESS_KEY_ID" not in env
        assert "AWS_SECRET_ACCESS_KEY" not in env
        assert "RELAYFLOW_MONGODB_URI" not in env
        assert "RELAYFLOW_WEBHOOK_MASTER_KEY" not in env
        assert container["LogConfiguration"]["LogDriver"] == "awslogs"
        if name in ("Outbox", "Consumer"):
            assert env["RELAYFLOW_SQS_QUEUE_URL"] == imported("EventQueueUrl")
            assert task["TaskRoleArn"] == {
                "Fn::GetAtt": [
                    "PublisherTaskRole" if name == "Outbox" else "ConsumerTaskRole",
                    "Arn",
                ]
            }
        else:
            assert "RELAYFLOW_SQS_QUEUE_URL" not in env
            assert "TaskRoleArn" not in task
    index = resources["IndexTaskDefinition"]["Properties"]["ContainerDefinitions"][0]
    assert index["Command"] == ["python", "-m", "relayflow.indexes"]
    assert "HealthCheck" not in index


def test_role_actions_and_resources_are_scoped() -> None:
    resources = load("runtime")["Resources"]
    for name, actions in (
        ("PublisherTaskRole", ["sqs:SendMessage"]),
        ("ConsumerTaskRole", ["sqs:ReceiveMessage", "sqs:DeleteMessage"]),
    ):
        [policy] = resources[name]["Properties"]["Policies"]
        [rule] = policy["PolicyDocument"]["Statement"]
        assert rule["Action"] == actions
        assert rule["Resource"] == imported("EventQueueArn")

    [policy] = resources["ExecutionRole"]["Properties"]["Policies"]
    rules = policy["PolicyDocument"]["Statement"]
    assert [r["Action"] for r in rules if r["Resource"] == "*"] == [
        ["ecr:GetAuthorizationToken"]
    ]
    assert all(not action.startswith("sqs:") for r in rules for action in r["Action"])
    [secret] = [r for r in rules if "secretsmanager:GetSecretValue" in r["Action"]]
    assert secret["Resource"] == [
        {"Ref": "MongoUriSecretArn"},
        {"Ref": "WebhookKeySecretArn"},
    ]


def test_tls_and_isolated_health_checks() -> None:
    resources = load("runtime")["Resources"]
    listener = resources["HttpsListener"]["Properties"]
    assert (listener["Protocol"], listener["Port"]) == ("HTTPS", 443)
    assert listener["Certificates"] == [{"CertificateArn": {"Ref": "CertificateArn"}}]
    assert resources["Alb"]["Properties"]["Subnets"] == {"Ref": "PublicSubnets"}
    assert resources["ApiTargetGroup"]["Properties"]["HealthCheckPath"] == "/ready"
    assert resources["ApiTargetGroup"]["Properties"]["TargetType"] == "ip"
    ingress = resources["ApiIngressFromAlb"]["Properties"]
    assert ingress["FromPort"] == ingress["ToPort"] == 8000
    assert ingress["SourceSecurityGroupId"] == {
        "Fn::GetAtt": ["AlbSecurityGroup", "GroupId"]
    }
    assert "SecurityGroupIngress" not in resources["WorkerSecurityGroup"]["Properties"]
    [rule] = resources["AlbSecurityGroup"]["Properties"]["SecurityGroupIngress"]
    assert rule["CidrIp"] == {"Ref": "ClientCidr"}
    assert rule["FromPort"] == rule["ToPort"] == 443


def test_alarms_match_runtime_emissions() -> None:
    resources = load("runtime")["Resources"]
    failure = resources["TerminalFailureAlarm"]["Properties"]
    assert failure["Namespace"] == "RelayFlow"
    assert failure["MetricName"] == "DeliveryTerminalFailureCount"
    assert {d["Name"]: d["Value"] for d in failure["Dimensions"]} == {
        "Service": "delivery",
        "Environment": "production",
    }
    alarm = resources["DlqAlarm"]["Properties"]
    assert alarm["MetricName"] == "ApproximateNumberOfMessagesVisible"
    assert alarm["Dimensions"] == [
        {"Name": "QueueName", "Value": imported("DeadLetterQueueName")}
    ]
    assert alarm["Threshold"] == 1
    assert alarm["TreatMissingData"] == "notBreaching"


def test_every_runtime_import_exists_and_refs_resolve() -> None:
    foundation = load("foundation")
    runtime = load("runtime")
    serialized = json.dumps(runtime)
    imports = re.findall(r"\$\{FoundationStackName\}-([A-Za-z]+)", serialized)
    assert imports
    assert set(imports) <= set(foundation["Outputs"])
    for name in ("foundation", "runtime"):
        template = load(name)
        symbols = set(template["Parameters"]) | set(template["Resources"])
        serialized = json.dumps(template)
        for ref in re.findall(r'"Ref": "([^"]+)"', serialized):
            assert ref in symbols or ref.startswith("AWS::")
        for ref in re.findall(r'"Fn::GetAtt": \["([^"]+)"', serialized):
            assert ref in template["Resources"]
