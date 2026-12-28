# Operational monitoring

The publisher, SQS consumer and HTTPS delivery workers emit one-line JSON
records using CloudWatch Embedded Metric Format (EMF). Each service uses
the RelayFlow namespace and the dimensions Service and Environment.
Delivery IDs appear only as searchable log fields, not as metric dimensions.
Endpoint URLs, payloads, credentials, signatures, lease and receipt tokens,
and exception messages are not included.

## Metrics

Use Sum over a common time interval for the following counters.

| Metric | Meaning |
| --- | --- |
| OutboxPublishedCount | Queue send followed by a matching persisted publish acknowledgement |
| OutboxSendFailureCount | Send failure followed by a matching reschedule |
| QueueAcknowledgedCount | Reference scheduled and SQS delete returned successfully |
| QueueInvalidReferenceCount | Invalid queue body received (redelivery may count again) |
| QueueMissingEventCount | Valid reference without a stored event |
| DeliveryAttemptCount | Completed attempt recorded by its current lease |
| DeliverySucceededCount | Completed effective 2xx attempt |
| DeliveryFailedAttemptCount | Completed failed attempt, including failures that will retry |
| DeliverySkippedCount | Recorded skip without a successful send |
| DeliveryRetryScheduledCount | Failed attempt persisted with another attempt scheduled |
| DeliveryTerminalFailureCount | Permanent or exhausted failure, including expired final leases |
| DeliveryAttemptLimitCount | Due job closed because its claim budget is spent |
| DeliveryStaleLeaseCount | Worker attempted completion after its lease changed |

DeliveryAttemptLatencyMs measures elapsed wall-clock time from claim to the
attempt result (before the finish write returns); use Average and p95 where
appropriate. It includes database reads and network I/O, not queue wait or
end-to-end event latency. Use synchronized clocks.

Attempt success rate = 100 * Sum(DeliverySucceededCount) /
Sum(DeliveryAttemptCount). Show missing data when the denominator is zero.
This is an attempt-level rate, not unique-event success or an SLA.
Retries that are later successful are still included in prior failure counts.
The final-lease failure metric can occur without a completed attempt.
Counters are best-effort: a crash after a database write or queue ack but before
logging may lose a metric. MongoDB remains the source of truth for outcomes.

## Local checks (no AWS credentials or resources required)

After starting the local stack and confirming the redrive setup:

```powershell
uv run python -m relayflow.local_dlq
uv run python -m relayflow.monitor
docker compose logs --no-color --tail 50 worker consumer
```

The monitor reads approximate visible, in-flight and delayed message counts
from the local source and DLQ. It does not receive, delete or redrive messages.
It uses the fixed loopback ElasticMQ endpoint, not AWS. If the DLQ is missing,
configure the local redrive policy using the existing local_dlq command.
The source queue can be empty while durable MongoDB jobs are waiting to send.
Read local delivery and outbox state with:

```powershell
@'
db.getSiblingDB("relayflow").deliveries.aggregate([{$group:{_id:"$status",count:{$sum:1}}}]).toArray()
db.getSiblingDB("relayflow").outbox.aggregate([{$group:{_id:"$status",count:{$sum:1}}}]).toArray()
'@ | docker compose exec -T mongodb mongosh --quiet
```

These aggregations
scan the collections; use sparingly on large datasets.

## AWS deployment wiring (not deployed)

When running on ECS Fargate, route container stdout to CloudWatch Logs with the
awslogs driver. Configure the execution role for log streams and log events;
EMF extraction does not need a separate PutMetricData call. Set
RELAYFLOW_ENVIRONMENT consistently on every deployed worker. Use the
RelayFlow namespace and exact Service/Environment dimensions for dashboards.
Create alarms only after collecting a representative baseline and reviewing
CloudWatch cost. Keep IDs as logs, not custom metric dimensions. Manage
log retention and permissions; there is no new AWS setup in this PR.

Use native AWS/SQS metrics per QueueName for
ApproximateNumberOfMessagesVisible, ApproximateNumberOfMessagesNotVisible,
ApproximateNumberOfMessagesDelayed and ApproximateAgeOfOldestMessage.
Alarm on visible messages in the DLQ and sustained source queue backlog/age.
Do not treat an SQS queue depth of zero as proof that all deliveries finished.
MongoDB job backlog needs separate monitoring in a deployed environment.

Official reference:
https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format_Specification.html
https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-available-cloudwatch-metrics.html
