# AWS foundation stack

This template has not been deployed. Its purpose is to separate persistent
queue, image and log resources from replaceable ECS tasks. Nothing in local
Compose or GitHub Actions requires an AWS account.

`infra/aws/foundation.json` defines:

- Standard SQS source and dead-letter queues, SSE-SQS encryption, 30-second
  source visibility, three-second receive wait, four-day source retention and
  14-day DLQ retention. Five receives trigger native redrive.
- A DLQ redrive allow policy scoped to the named source queue. Its ARN is
  constructed from the validated prefix, avoiding a circular stack reference.
- A queue resource policy denying non-TLS access by non-service principals.
- Private Amazon ECR with AES256 encryption, immutable tags and scan on push.
  The repository is not force-emptied when the stack is deleted.
- A shared CloudWatch Logs group with 14-day retention. Its stream prefixes
  will distinguish services. Exports expose names/ARNs/URLs, not credentials.

SQS delivers references at least once. The MongoDB delivery ledger and
idempotent consumer, not SQS, govern business effects and retry state.

## Validate without AWS credentials

From the repository root:

```powershell
uv run pytest tests/infra/test_aws_foundation.py -q -W error
uvx --from cfn-lint==1.64.0 cfn-lint -r us-east-1 --non-zero-exit-code error -t infra/aws/foundation.json
```

The contract tests check application invariants; cfn-lint checks AWS resource
schemas. Neither proves API permissions/network behavior in a deployed account.
The first uvx invocation downloads the pinned linter and its dependencies.
No CloudFormation stack is created by either command.

## Deployment gate

Do not create the stack until cost, account, region, DNS/TLS, private subnet
egress and Atlas access have been reviewed. Use a fresh name prefix for each
deployment and keep the stack exports in the same account/region as runtime.
A subsequent runtime stack imports the foundation outputs; delete runtime
first. Deleting the foundation deletes messages and logs, and a nonempty ECR
repository will block deletion. Preserve anything needed before cleanup.

Official references:

- https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-sqs-queue.html
- https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-ecr-repository.html
- https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html
